"""Upload operator files and follow their import.

The upload is written to disk as it arrives and queued; app/worker.py reads
it into ClickHouse (see app/core/importer.py). The browser can be closed once
the upload itself has finished.
"""

import asyncio
import os
import shutil
from typing import List, Optional

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from pydantic import BaseModel
from starlette.requests import ClientDisconnect

from app.core import database, import_jobs
from app.core.config import settings
from app.core.database import get_clickhouse_client
from app.core.file_detect import detect
from app.core.schema import legacy_ipdr_count

router = APIRouter()

SUPPORTED_FILE_TYPES = ["CDR", "IPDR", "GPRS"]
# Where the records came from. All kinds go into the same tables:
#   MOBILE:  data requested for one suspect number (MSISDN)
#   DUMP:    tower dump, i.e. every number seen on a cell ID in a time window
#   APPDUMP: every number that contacted one destination IP (an app's server)
SUPPORTED_SOURCE_TYPES = ["MOBILE", "DUMP", "APPDUMP"]
ACCEPTED_EXTENSIONS = (".csv", ".txt", ".xlsx", ".xls")
# Free disk space that must remain after an upload
DISK_RESERVE_BYTES = 2 * 1024**3


def _pool():
    if database.postgres_pool is None:
        raise HTTPException(status_code=503, detail="PostgreSQL is not available.")
    return database.postgres_pool


def _check_choice(file_type: str, source_type: str) -> tuple:
    ft, st = file_type.upper().strip(), source_type.upper().strip()
    if ft not in SUPPORTED_FILE_TYPES:
        raise HTTPException(400, f"Invalid file_type. Supported: {', '.join(SUPPORTED_FILE_TYPES)}.")
    if st not in SUPPORTED_SOURCE_TYPES:
        raise HTTPException(400, f"Invalid source_type. Supported: {', '.join(SUPPORTED_SOURCE_TYPES)}.")
    return ft, st


async def _refuse_next_to_legacy(case_id: str, file_type: str) -> None:
    if file_type != "IPDR":
        return
    count = await asyncio.to_thread(lambda: legacy_ipdr_count(get_clickhouse_client(), case_id))
    if count:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Case {case_id} has {count:,} IPDR records from an older version of this program. "
                "New IPDR files could be stored twice next to them. Delete the old records and "
                "upload their original files again, or wait until they expire (15 days after upload)."
            ),
        )


def _check_file(filename: str, size: Optional[int]) -> str:
    name = os.path.basename((filename or "").replace("\\", "/")).strip()
    if not name.lower().endswith(ACCEPTED_EXTENSIONS):
        raise HTTPException(400, "Unsupported file type: use .csv, .txt, .xlsx or .xls.")
    os.makedirs(settings.IMPORT_DIR, exist_ok=True)
    if size and shutil.disk_usage(settings.IMPORT_DIR).free < size + DISK_RESERVE_BYTES:
        raise HTTPException(507, "Not enough free disk space on the server for this file.")
    return name


async def _save(chunks, path: str) -> int:
    """Write an async stream of bytes to path. Leaves nothing behind on failure."""
    size = 0
    try:
        with open(path, "wb") as f:
            async for chunk in chunks:
                if chunk:
                    await asyncio.to_thread(f.write, chunk)
                    size += len(chunk)
    except BaseException:
        import_jobs.remove_file(path)
        raise
    return size


async def _queue(chunks, filename: str, case_id: str, file_type: str, operator: str,
                 source_type: str, ask: bool) -> dict:
    """Save one upload and add its job."""
    job_id = import_jobs.new_job_id()
    path = import_jobs.file_path(job_id, filename)
    size = await _save(chunks, path)
    try:
        if not size:
            raise HTTPException(400, "Uploaded file is empty.")
        detected = {}
        if ask:
            found = await asyncio.to_thread(detect, path, filename)
            detected = found.conflicts(operator, file_type, source_type)
        return await import_jobs.add(
            _pool(), job_id, case_id=case_id, filename=filename, file_type=file_type,
            operator=operator, source_type=source_type, size_bytes=size, path=path, detected=detected,
        )
    except BaseException:
        import_jobs.remove_file(path)
        raise


@router.post("/jobs")
async def create_import_job(
    request: Request,
    case_id: str,
    filename: str,
    file_type: str,
    operator: str = "UNKNOWN",
    source_type: str = "MOBILE",
    confirmed: bool = Query(False, description="Import as chosen, whatever the file looks like"),
):
    """Queue one file. The request body is the file itself, written to disk as
    it arrives. When the file looks like something else than chosen, the job
    waits in NEEDS_CONFIRM with the differences in `detected`."""
    case_id = case_id.strip()
    if not case_id:
        raise HTTPException(400, "case_id is required.")
    ft, st = _check_choice(file_type, source_type)
    _pool()
    await _refuse_next_to_legacy(case_id, ft)
    length = request.headers.get("content-length")
    name = _check_file(filename, int(length) if length and length.isdigit() else None)
    try:
        return await _queue(
            request.stream(), name, case_id, ft, operator.upper().strip() or "UNKNOWN", st, not confirmed
        )
    except ClientDisconnect:
        raise HTTPException(400, "The upload was interrupted.")


@router.get("/jobs")
async def list_import_jobs(case_id: str):
    """The case's latest 200 imports, oldest first."""
    return {"jobs": await import_jobs.list_jobs(_pool(), case_id.strip())}


class ConfirmRequest(BaseModel):
    operator: str
    file_type: str
    source_type: str


def _found(job: Optional[dict], detail: str) -> dict:
    if job is None:
        raise HTTPException(409, detail)
    return job


@router.post("/jobs/{job_id}/confirm")
async def confirm_import_job(job_id: str, req: ConfirmRequest):
    """Answer a NEEDS_CONFIRM job: import it with these values."""
    ft, st = _check_choice(req.file_type, req.source_type)
    job = await import_jobs.get(_pool(), job_id)
    if job is None:
        raise HTTPException(404, "No such import.")
    await _refuse_next_to_legacy(job["case_id"], ft)
    return _found(
        await import_jobs.confirm(_pool(), job_id, req.operator.upper().strip() or "UNKNOWN", ft, st),
        "This import is not waiting for an answer.",
    )


@router.post("/jobs/{job_id}/retry")
async def retry_import_job(job_id: str):
    return _found(
        await import_jobs.retry(_pool(), job_id),
        "Only a failed import whose file is still on the server can be tried again.",
    )


@router.post("/jobs/{job_id}/cancel")
async def cancel_import_job(job_id: str):
    job = await import_jobs.cancel(_pool(), job_id)
    if job is None:
        raise HTTPException(404, "No such import.")
    return job


@router.get("/legacy")
def legacy_records(case_id: str):
    """IPDR records of the case stored by an older version (see legacy_ipdr_count)."""
    client = get_clickhouse_client()
    files = client.query(
        "SELECT file_id, count(), toString(min(ingested_at) + INTERVAL 15 DAY) "
        "FROM forensic_logs.ipdr_records "
        "WHERE case_id = {case_id:String} AND import_id = '' GROUP BY file_id ORDER BY file_id",
        parameters={"case_id": case_id.strip()},
    ).result_rows
    return {
        "records": sum(f[1] for f in files),
        "files": [{"filename": f[0], "records": f[1], "expires": f[2]} for f in files],
    }


@router.delete("/legacy")
def delete_legacy_records(case_id: str, expected_records: int):
    """Delete them. expected_records must be the number shown to the officer."""
    case_id = case_id.strip()
    client = get_clickhouse_client()
    count = legacy_ipdr_count(client, case_id)
    if count != expected_records:
        raise HTTPException(409, f"The case now has {count:,} such records. Check again before deleting.")
    params = {"case_id": case_id}
    # The app analysis was made from them: it has to be run again
    client.command(
        "DELETE FROM forensic_logs.ipdr_app_events WHERE case_id = {case_id:String}", parameters=params
    )
    client.command(
        "DELETE FROM forensic_logs.ipdr_records WHERE case_id = {case_id:String} AND import_id = ''",
        parameters=params,
    )
    return {"deleted": count}


async def _chunks_of(upload: UploadFile):
    while chunk := await upload.read(1024 * 1024):
        yield chunk


@router.post("/upload")
async def upload_telecom_dump(
    case_id: str = Form(...),
    file_type: str = Form(...),
    operator: str = Form("UNKNOWN"),
    source_type: str = Form("MOBILE"),
    files: Optional[List[UploadFile]] = File(None),
    file: Optional[UploadFile] = File(None),  # legacy single-file field
):
    """Import files and wait for the result (for scripts; the website uses /jobs).

    Files are imported as chosen, without the check for a wrong operator."""
    ft, st = _check_choice(file_type, source_type)
    case_id, operator = case_id.strip(), operator.upper().strip() or "UNKNOWN"
    uploads = list(files or []) + ([file] if file is not None else [])
    if not uploads:
        raise HTTPException(status_code=400, detail="No files uploaded.")
    await _refuse_next_to_legacy(case_id, ft)

    results = []
    for upload in uploads:
        name = upload.filename or "unnamed"
        try:
            name = _check_file(name, upload.size)
            job = await _queue(_chunks_of(upload), name, case_id, ft, operator, st, ask=False)
            while job["state"] not in ("DONE", "FAILED", "CANCELLED"):
                await asyncio.sleep(0.5)
                job = await import_jobs.get(_pool(), job["job_id"])
            if job["state"] == "DONE":
                results.append({"filename": name, "status": "SUCCESS", **job["result"]})
            else:
                error = job["error"] or "The import was cancelled."
                results.append({"filename": name, "status": "FAILED", "error": error})
        except HTTPException as e:
            results.append({"filename": name, "status": "FAILED", "error": e.detail})
        finally:
            await upload.close()

    succeeded = [r for r in results if r["status"] == "SUCCESS"]
    if not succeeded:
        raise HTTPException(400, "; ".join(f"{r['filename']}: {r['error']}" for r in results))
    return {
        "status": "SUCCESS" if len(succeeded) == len(results) else "PARTIAL",
        "case_id": case_id,
        "file_type": ft,
        "source_type": st,
        "filename": results[0]["filename"],
        "rows_ingested": sum(r["rows_ingested"] for r in succeeded),
        "duplicates_ignored": sum(r["duplicates_ignored"] for r in succeeded),
        "files": results,
    }
