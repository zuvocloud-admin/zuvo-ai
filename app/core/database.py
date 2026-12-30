from typing import AsyncGenerator
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import declarative_base
from app.core.config import settings
from app.core.logging import logger

# Base Model for all DB entities
Base = declarative_base()

# Configure Async Engine
engine_kwargs = {"echo": settings.database.echo_sql}
if "sqlite" in settings.database.url:
    engine_kwargs["connect_args"] = {"check_same_thread": False}
else:
    engine_kwargs["pool_size"] = settings.database.pool_size
    engine_kwargs["max_overflow"] = settings.database.max_overflow

async_engine = create_async_engine(settings.database.url, **engine_kwargs)

# Async Session Factory
AsyncSessionFactory = async_sessionmaker(
    bind=async_engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autocommit=False,
    autoflush=False,
)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """Dependency provider for FastAPI route handlers."""
    async with AsyncSessionFactory() as session:
        try:
            yield session
        except Exception as e:
            await session.rollback()
            logger.error(f"Database session rollback due to exception: {e}")
            raise
        finally:
            await session.close()


_SCHEMA_UPGRADES = [
    ("users", "email", "VARCHAR(255)"),
    ("users", "password_hash", "VARCHAR(255)"),
    ("users", "last_login_at", "TIMESTAMP"),
    ("whatsapp_numbers", "waba_id", "VARCHAR(64)"),
    ("whatsapp_numbers", "access_token_encrypted", "TEXT"),
]


async def _ensure_schema_columns(conn) -> None:
    """Safely adds new nullable columns to existing tables on startup."""
    is_pg = conn.dialect.name == "postgresql"
    for table, column, col_type in _SCHEMA_UPGRADES:
        try:
            if is_pg:
                await conn.execute(
                    text(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {column} {col_type}")
                )
            else:
                res = await conn.execute(text(f"PRAGMA table_info({table})"))
                cols = {row[1] for row in res.fetchall()}
                if column not in cols:
                    await conn.execute(
                        text(f"ALTER TABLE {table} ADD COLUMN {column} {col_type}")
                    )
        except Exception as e:
            logger.warning(f"Schema upgrade skipped for {table}.{column}: {e}")

    if is_pg:
        try:
            await conn.execute(
                text("CREATE UNIQUE INDEX IF NOT EXISTS ix_users_email ON users (email)")
            )
            await conn.execute(
                text("CREATE INDEX IF NOT EXISTS ix_whatsapp_numbers_waba_id ON whatsapp_numbers (waba_id)")
            )
        except Exception as e:
            logger.warning(f"Index creation skipped: {e}")


async def init_db():
    """Initializes schema tables and applies additive column upgrades."""
    async with async_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await _ensure_schema_columns(conn)
    logger.info("Database schema initialized successfully.")
