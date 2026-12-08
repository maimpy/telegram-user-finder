import asyncpg

from config import DATABASE_URL

SCHEMA = """
CREATE TABLE IF NOT EXISTS account_state (
    phone        TEXT PRIMARY KEY,
    session      TEXT NOT NULL,
    state        TEXT NOT NULL,            -- active / cooling / warmup / burned
    flood_count  INT  NOT NULL DEFAULT 0,
    return_at    TIMESTAMPTZ,
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS request_log (
    id          BIGSERIAL PRIMARY KEY,
    phone       TEXT NOT NULL,
    operation   TEXT NOT NULL,
    outcome     TEXT NOT NULL,             -- found / not_found / timeout / flood / error
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""


class Database:
    def __init__(self):
        self.pool = None

    async def connect(self):
        self.pool = await asyncpg.create_pool(DATABASE_URL, min_size=1, max_size=5)
        async with self.pool.acquire() as conn:
            await conn.execute(SCHEMA)

    async def save_account_state(self, phone, session, state, flood_count, return_at):
        async with self.pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO account_state (phone, session, state, flood_count, return_at, updated_at)
                VALUES ($1, $2, $3, $4, $5, now())
                ON CONFLICT (phone) DO UPDATE SET
                    session     = EXCLUDED.session,
                    state       = EXCLUDED.state,
                    flood_count = EXCLUDED.flood_count,
                    return_at   = EXCLUDED.return_at,
                    updated_at  = now()
                """,
                phone, session, state, flood_count, return_at,
            )

    async def load_account_states(self):
        async with self.pool.acquire() as conn:
            rows = await conn.fetch("SELECT * FROM account_state")
        return {r["phone"]: dict(r) for r in rows}

    async def log_request(self, phone, operation, outcome):
        async with self.pool.acquire() as conn:
            await conn.execute(
                "INSERT INTO request_log (phone, operation, outcome) VALUES ($1, $2, $3)",
                phone, operation, outcome,
            )

    async def save_found_user(self, username):
        """Зберігає знайденого користувача у таблицю found_users (без дублікатів)."""
        async with self.pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO found_users (username, found_at)
                SELECT $1, now()
                WHERE NOT EXISTS (
                    SELECT 1 FROM found_users WHERE username = $1
                )
                """,
                username,
            )

    async def close(self):
        if self.pool:
            await self.pool.close()
        self.pool = None