"""Import worker: runs the queued file imports, one at a time.

    python -m app.worker

A separate process (service import_worker in docker-compose.yml), so that
reading a large file never slows down the API, and memory is bounded by one
import. Run exactly one worker: on start it takes back jobs that were running
when the previous one stopped.
"""

import asyncio
import logging
import os
import time

import asyncpg

from app.core import import_jobs
from app.core.config import settings
from app.core.database import get_clickhouse_client
from app.core.importer import ImportCancelled, discard_import, import_file

logger = logging.getLogger("app.worker")

POLL_SECONDS = 1.0
CLEANUP_SECONDS = 3600


async def connect() -> asyncpg.Connection:
    """Wait until Postgres is up and the backend has created the jobs table."""
    while True:
        try:
            conn = await asyncpg.connect(
                host=settings.POSTGRES_HOST, port=settings.POSTGRES_PORT, user=settings.POSTGRES_USER,
                password=settings.POSTGRES_PASSWORD, database=settings.POSTGRES_DB,
            )
            if await conn.fetchval("SELECT to_regclass('import_jobs') IS NOT NULL"):
                return conn
            await conn.close()
        except (OSError, asyncpg.PostgresError) as e:
            logger.info("Waiting for PostgreSQL (%s)", type(e).__name__)
        await asyncio.sleep(3)


async def run_job(conn, job: dict) -> None:
    job_id = job["job_id"]
    status = {"state": "READING", "rows": 0, "percent": 0, "cancel": False}
    size = max(job["size_bytes"], 1)
    logger.info("Import %s started: %s", job_id, job["filename"])
    started = time.monotonic()

    def progress(state: str, rows: int) -> None:
        status["state"], status["rows"] = state, rows
        # The size of the stored data is not known: estimate from rows and
        # average row length (about 280 bytes), and stop at 90 % while reading
        status["percent"] = 95 if state == "SAVING" else min(90, int(rows * 280 * 90 / size))

    work = asyncio.create_task(
        asyncio.to_thread(
            import_file, job["file_path"], job["filename"], job["case_id"], job["file_type"],
            job["operator"], job["source_type"], job_id, progress, lambda: status["cancel"],
        )
    )
    while not work.done():
        await asyncio.wait({work}, timeout=POLL_SECONDS)
        if not work.done():
            status["cancel"] = await import_jobs.report(
                conn, job_id, status["state"], status["rows"], status["percent"]
            )
    try:
        result = work.result()
    except ImportCancelled:
        await import_jobs.finish(conn, job_id, "CANCELLED")
        import_jobs.remove_file(job["file_path"])
        logger.info("Import %s cancelled", job_id)
    except Exception as e:
        logger.exception("Import %s failed", job_id)
        message = str(e) if isinstance(e, ValueError) else f"{type(e).__name__}: {e}"
        # The file stays for a retry, e.g. after a full disk
        await import_jobs.finish(conn, job_id, "FAILED", error=message[:1000], keep_file=True)
    else:
        await import_jobs.finish(conn, job_id, "DONE", result=result)
        import_jobs.remove_file(job["file_path"])
        logger.info("Import %s done in %.0f s: %s", job_id, time.monotonic() - started, result)


async def recover(conn) -> None:
    """Start jobs again that were cut off, without their half-written rows."""
    for job in await import_jobs.interrupted(conn):
        logger.info("Import %s was interrupted: starting it again", job["job_id"])
        await asyncio.to_thread(
            lambda: discard_import(
                get_clickhouse_client(), job["job_id"], job["case_id"], job["file_type"]
            )
        )
        await import_jobs.requeue(conn, job["job_id"])


async def main() -> None:
    os.makedirs(settings.IMPORT_DIR, exist_ok=True)
    conn = await connect()
    await recover(conn)
    last_cleanup = 0.0
    while True:
        if time.monotonic() - last_cleanup > CLEANUP_SECONDS or not last_cleanup:
            await import_jobs.delete_old_files(conn)
            last_cleanup = time.monotonic()
        job = await import_jobs.claim_next(conn)
        if job:
            await run_job(conn, job)
        else:
            await asyncio.sleep(POLL_SECONDS)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    # Any lost connection ends the process; Docker starts it again and
    # recover() continues where it stopped.
    asyncio.run(main())
