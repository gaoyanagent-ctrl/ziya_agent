"""Optional local counters. Never pass request content or credentials."""

import logging
import os
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timedelta, timezone

DB = os.getenv("USAGE_DB")
ZONE = timezone(timedelta(hours=8))


def count(agent, backend, outcome, start):
    if not DB or not agent:
        return
    elapsed = max(0, round((time.monotonic() - start) * 1000))
    now = datetime.now(ZONE)
    try:
        with closing(sqlite3.connect(DB, timeout=0.3)) as conn, conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS usage(
                day TEXT, agent TEXT, backend TEXT, outcome TEXT,
                calls INTEGER, elapsed INTEGER, latest INTEGER,
                PRIMARY KEY(day,agent,backend,outcome))""")
            conn.execute(
                """INSERT INTO usage VALUES(?,?,?,?,1,?,?)
                ON CONFLICT(day,agent,backend,outcome) DO UPDATE SET
                calls=calls+1,elapsed=elapsed+excluded.elapsed,latest=excluded.latest""",
                (now.date().isoformat(), agent, backend, outcome, elapsed, int(now.timestamp())),
            )
    except sqlite3.Error:
        logging.getLogger("uvicorn.error").warning("Cannot write usage counters")
