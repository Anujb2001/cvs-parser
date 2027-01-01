from pydantic_settings import BaseSettings

class Settings(BaseSettings):
    PROJECT_NAME: str = "Forensic Intelligence Platform"
    API_V1_STR: str = "/api/v1"
    
    # ClickHouse Configuration
    CLICKHOUSE_HOST: str = "clickhouse_db"
    CLICKHOUSE_PORT: int = 8123
    CLICKHOUSE_USER: str = "clickhouse_admin"
    CLICKHOUSE_PASSWORD: str = "LocalClickhousePassword123!"
    CLICKHOUSE_DB: str = "forensic_logs"
    
    # PostgreSQL Configuration
    POSTGRES_HOST: str = "postgres_db"
    POSTGRES_PORT: int = 5432
    POSTGRES_USER: str = "lea_admin"
    POSTGRES_PASSWORD: str = "LocalSecurePassword123!"
    POSTGRES_DB: str = "forensic_db"
    
    # Ollama Local LLM Configuration
    OLLAMA_HOST: str = "http://host.docker.internal:11434"
    OLLAMA_MODEL: str = "qwen2.5-coder:7b"
    # Seconds Ollama keeps the model in RAM after a request; negative = forever.
    # Avoids the ~2 min cold start (model load + system-prompt evaluation on CPU).
    OLLAMA_KEEP_ALIVE: int = -1
    # Must exceed a cold start on CPU-only hardware (~150 s measured on the dev laptop).
    OLLAMA_TIMEOUT_SECONDS: float = 300.0
    # Upper bound on generated tokens, so a rambling answer cannot run for minutes.
    OLLAMA_NUM_PREDICT: int = 256
    # Load the model and cache the system prompt when the backend starts.
    OLLAMA_WARMUP_ON_STARTUP: bool = True

    # AI query results: LIMIT added when the SQL has none, and hard cap on rows
    # kept per result (ClickHouse stops reading there).
    AGENT_MAX_RESULT_ROWS: int = 50000
    # Rows sent with the answer; the Data Grid fetches the rest page by page.
    AGENT_PAGE_SIZE: int = 1000
    # Recent results kept in memory for paging, and for how long.
    AGENT_RESULT_CACHE_SIZE: int = 4
    AGENT_RESULT_TTL_SECONDS: int = 1800

    # Offline IP owner database (IPtoASN), mounted from ip_data/: see ip_data/README.md
    IP_OWNER_FILE: str = "/app/ip_data/ip2asn-combined.tsv.gz"

    # Uploaded files wait here until the import worker has read them; they are
    # deleted after the import. Shared by the backend and the worker.
    IMPORT_DIR: str = "/data/imports"
    # Rows parsed and sent to ClickHouse at a time: bounds the worker's memory.
    IMPORT_BATCH_ROWS: int = 200000
    # Files of failed or unconfirmed imports are kept this long for a retry.
    IMPORT_KEEP_DAYS: int = 3

settings = Settings()