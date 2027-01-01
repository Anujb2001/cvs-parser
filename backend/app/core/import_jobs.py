"""Queue of file imports in PostgreSQL (table import_jobs).

The API adds jobs; app/worker.py runs them one at a time. A job survives
closing the browser and restarting the containers.

States:  NEEDS_CONFIRM -> WAITING -> READING -> SAVING -> DONE
                                          or FAILED / CANCELLED
"""

import json
import logging
import os
import uuid
from typing import List, Optional

from app.core.config import settings

logger = logging.getLogger(__name__)

RUNNING = ("READING", "SAVING")
COLUMNS = (
    "job_id, case_id, filename, file_type, operator, source_type, size_bytes, state, detected, "
    "rows_read, percent, result, error, created_at, updated_at, file_path IS NOT NULL AS has_file"
)


def new_job_id() -> str:
    return uuid.uuid4().hex


def file_path(job_id: str, filename: str) -> str:
    """Where the upload is kept. Named by job, never by the officer's file name."""
    return os.path.join(settings.IMPORT_DIR, job_id + os.path.splitext(filename)[1].lower())


def remove_file(path: Optional[str]) -> None:
    if path:
        try:
            os.remove(path)
        except FileNotFoundError:
            pass


def as_dict(row) -> dict:
    job = dict(row)
    for key in ("detected", "result"):
        job[key] = json.loads(job[key]) if job[key] else None
    for key in ("created_at", "updated_at"):
        job[key] = job[key].isoformat()
    return job


async def add(pool, job_id: str, *, case_id: str, filename: str, file_type: str, operator: str,
              source_type: str, size_bytes: int, path: str, detected: dict) -> dict:
    row = await pool.fetchrow(
        f"""INSERT INTO import_jobs (job_id, case_id, filename, file_type, operator, source_type,
                                     size_bytes, file_path, state, detected)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10) RETURNING {COLUMNS}""",
        job_id, case_id, filename, file_type, operator, source_type, size_bytes, path,
        "NEEDS_CONFIRM" if detected else "WAITING", json.dumps(detected) if detected else None,
    )
    return as_dict(row)


async def get(pool, job_id: str) -> Optional[dict]:
    row = await pool.fetchrow(f"SELECT {COLUMNS} FROM import_jobs WHERE job_id = $1", job_id)
    return as_dict(row) if row else None


async def list_jobs(pool, case_id: str, limit: int = 200) -> List[dict]:
    rows = await pool.fetch(
        f"""SELECT * FROM (
                SELECT {COLUMNS} FROM import_jobs WHERE case_id = $1
                ORDER BY created_at DESC LIMIT $2
            ) recent ORDER BY created_at""",
        case_id, limit,
    )
    return [as_dict(r) for r in rows]


async def confirm(pool, job_id: str, operator: str, file_type: str, source_type: str) -> Optional[dict]:
    """Start a job that waited for the officer's answer."""
    row = await pool.fetchrow(
        f"""UPDATE import_jobs SET state = 'WAITING', operator = $2, file_type = $3, source_type = $4,
                                   updated_at = now()
            WHERE job_id = $1 AND state = 'NEEDS_CONFIRM' RETURNING {COLUMNS}""",
        job_id, operator, file_type, source_type,
    )
    return as_dict(row) if row else None


async def retry(pool, job_id: str) -> Optional[dict]:
    row = await pool.fetchrow(
        f"""UPDATE import_jobs SET state = 'WAITING', error = NULL, rows_read = 0, percent = 0,
                                   cancel_requested = false, updated_at = now()
            WHERE job_id = $1 AND state = 'FAILED' AND file_path IS NOT NULL RETURNING {COLUMNS}""",
        job_id,
    )
    return as_dict(row) if row else None


async def cancel(pool, job_id: str) -> Optional[dict]:
    """Stop a job. A running one stops at its next batch; the worker then
    removes what it wrote."""
    row = await pool.fetchrow(
        """UPDATE import_jobs SET cancel_requested = true, updated_at = now()
           WHERE job_id = $1 AND state = ANY($2::text[]) RETURNING job_id""",
        job_id, list(RUNNING),
    )
    if row is None:
        # FOR UPDATE: keeps the worker from starting the job at this moment
        async with pool.acquire() as conn, conn.transaction():
            row = await conn.fetchrow(
                """SELECT file_path FROM import_jobs
                   WHERE job_id = $1 AND state IN ('NEEDS_CONFIRM', 'WAITING', 'FAILED') FOR UPDATE""",
                job_id,
            )
            if row:
                await conn.execute(
                    """UPDATE import_jobs SET state = 'CANCELLED', file_path = NULL, updated_at = now()
                       WHERE job_id = $1""",
                    job_id,
                )
        if row:
            remove_file(row["file_path"])
    return await get(pool, job_id)


# ---- Used by the worker ----

async def claim_next(conn) -> Optional[dict]:
    """Take the oldest waiting job."""
    row = await conn.fetchrow(
        """UPDATE import_jobs SET state = 'READING', updated_at = now()
           WHERE job_id = (SELECT job_id FROM import_jobs WHERE state = 'WAITING'
                           ORDER BY created_at LIMIT 1 FOR UPDATE SKIP LOCKED)
           RETURNING *"""
    )
    return dict(row) if row else None


async def report(conn, job_id: str, state: str, rows: int, percent: int) -> bool:
    """Save progress. Returns True when the officer asked to cancel."""
    return await conn.fetchval(
        """UPDATE import_jobs SET state = $2, rows_read = $3, percent = $4, updated_at = now()
           WHERE job_id = $1 RETURNING cancel_requested""",
        job_id, state, rows, percent,
    )


async def finish(conn, job_id: str, state: str, result: Optional[dict] = None,
                 error: Optional[str] = None, keep_file: bool = False) -> None:
    await conn.execute(
        """UPDATE import_jobs SET state = $2, result = $3, error = $4, updated_at = now(),
                  rows_read = coalesce($6, rows_read),
                  percent = CASE WHEN $2 = 'DONE' THEN 100 ELSE percent END,
                  file_path = CASE WHEN $5 THEN file_path END
           WHERE job_id = $1""",
        job_id, state, json.dumps(result) if result else None, error, keep_file,
        result["rows_in_file"] if result else None,
    )


async def interrupted(conn) -> List[dict]:
    """Jobs that were running when the worker stopped."""
    rows = await conn.fetch("SELECT * FROM import_jobs WHERE state = ANY($1::text[])", list(RUNNING))
    return [dict(r) for r in rows]


async def requeue(conn, job_id: str) -> None:
    await conn.execute(
        """UPDATE import_jobs SET state = 'WAITING', rows_read = 0, percent = 0, updated_at = now()
           WHERE job_id = $1""",
        job_id,
    )


async def delete_old_files(conn) -> None:
    """Files of failed or never confirmed imports are not kept for ever."""
    rows = await conn.fetch(
        """UPDATE import_jobs j SET file_path = NULL,
                  state = CASE WHEN j.state = 'NEEDS_CONFIRM' THEN 'CANCELLED' ELSE j.state END
           FROM (SELECT job_id, file_path FROM import_jobs
                 WHERE state IN ('FAILED', 'NEEDS_CONFIRM') AND file_path IS NOT NULL
                   AND updated_at < now() - make_interval(days => $1)) old
           WHERE j.job_id = old.job_id RETURNING old.file_path""",
        settings.IMPORT_KEEP_DAYS,
    )
    for row in rows:
        remove_file(row["file_path"])
