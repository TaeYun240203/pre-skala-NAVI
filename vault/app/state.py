from httpx import AsyncClient
from psycopg_pool import AsyncConnectionPool

from .config import Settings

settings: Settings | None = None
pool: AsyncConnectionPool | None = None
http: AsyncClient | None = None
