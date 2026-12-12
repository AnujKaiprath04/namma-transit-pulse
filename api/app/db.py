"""Async Postgres access for the API.

Why a pool of async connections: every endpoint is a single indexed query against small
serving tables, so the cost per request is dominated by connection setup unless connections
are reused. `psycopg_pool.AsyncConnectionPool` keeps a few open and hands them to requests
without blocking the event loop (which also serves the WebSocket).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

Row = dict[str, Any]


class Database:
    """Thin wrapper: open/close the pool and run read queries that return dict rows."""

    def __init__(self, dsn: str, min_size: int = 1, max_size: int = 10) -> None:
        self.pool = AsyncConnectionPool(
            dsn,
            min_size=min_size,
            max_size=max_size,
            open=False,
            kwargs={"autocommit": True, "row_factory": dict_row},
        )

    async def open(self) -> None:
        # wait=False: the API starts even if Postgres is still booting; /health reports it.
        await self.pool.open(wait=False)

    async def close(self) -> None:
        await self.pool.close()

    async def fetch_all(self, sql: str, params: Sequence[Any] | dict[str, Any] = ()) -> list[Row]:
        async with self.pool.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(sql, params)
            return await cur.fetchall()

    async def fetch_one(self, sql: str, params: Sequence[Any] | dict[str, Any] = ()) -> Row | None:
        async with self.pool.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(sql, params)
            return await cur.fetchone()
