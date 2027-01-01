import asyncio

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from contextlib import asynccontextmanager
from app.core.config import settings
from app.core import database
from app.core.database import init_postgres_pool
from app.core.schema import apply_clickhouse_migrations, apply_postgres_migrations
from app.core.ip_owner import load_ip_owners
from app.api import ingestion, analytics, agent, towers, locations, ipdr, area, identity, cases

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Initialize async database connection pools on startup
    await init_postgres_pool()

    # Bring existing database volumes up to the current schema. Postgres
    # first: the ClickHouse tower dictionary reads the Postgres cell_towers table.
    await apply_postgres_migrations(database.postgres_pool)
    await asyncio.to_thread(apply_clickhouse_migrations)

    # IP owner database: loads in the background (about a minute when the
    # file is new or changed); lookups return '' until it is ready.
    ip_owner_task = asyncio.create_task(asyncio.to_thread(load_ip_owners))

    # Warm up the local LLM in the background: on CPU this takes ~2 min, and
    # the API must be able to serve ingestion requests in the meantime.
    warmup_task = None
    if settings.OLLAMA_WARMUP_ON_STARTUP:
        warmup_task = asyncio.create_task(agent.warm_up_ollama())

    yield

    if warmup_task and not warmup_task.done():
        warmup_task.cancel()
    if not ip_owner_task.done():
        ip_owner_task.cancel()

app = FastAPI(
    title=settings.PROJECT_NAME,
    openapi_url=f"{settings.API_V1_STR}/openapi.json",
    lifespan=lifespan
)

# Enable CORS for React Frontend
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Mount API Routers
app.include_router(cases.router, prefix=f"{settings.API_V1_STR}/cases", tags=["Cases"])
app.include_router(ingestion.router, prefix=f"{settings.API_V1_STR}/ingest", tags=["Ingestion"])
app.include_router(analytics.router, prefix=f"{settings.API_V1_STR}/analytics", tags=["Analytics"])
app.include_router(agent.router, prefix=f"{settings.API_V1_STR}/agent", tags=["AI Agent"])
app.include_router(towers.router, prefix=f"{settings.API_V1_STR}/towers", tags=["Cell Towers"])
app.include_router(locations.router, prefix=f"{settings.API_V1_STR}/locations", tags=["Locations"])
app.include_router(area.router, prefix=f"{settings.API_V1_STR}/area", tags=["Area Search"])
app.include_router(identity.router, prefix=f"{settings.API_V1_STR}/identity", tags=["Numbers and IMEIs"])
app.include_router(ipdr.router, prefix=f"{settings.API_V1_STR}/ipdr", tags=["IPDR Analysis"])

@app.get("/health")
def health_check():
    return {"status": "HEALTHY", "air_gap_mode": True}