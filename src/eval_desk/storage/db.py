import json
import os
import sqlite3
import time
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from ..runner.clients import encode

Row = dict[str, Any]


class Store:
    def __init__(self, path: Path | None = None) -> None:
        load_dotenv(Path(".env"))
        self.path = path or Path(os.getenv("EVAL_DB") or "eval.sqlite3")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as db:
            # Concurrent first opens can return SQLITE_BUSY while changing
            # the journal mode, even with a connection busy timeout.
            deadline = time.monotonic() + 15
            while True:
                try:
                    db.execute("PRAGMA journal_mode=WAL").fetchone()
                    break
                except sqlite3.OperationalError as exc:
                    if (
                        getattr(exc, "sqlite_errorcode", None) != sqlite3.SQLITE_BUSY
                        or time.monotonic() >= deadline
                    ):
                        raise
                    time.sleep(0.05)
            db.executescript("""
   CREATE TABLE IF NOT EXISTS eval_runs(
    run_id INTEGER PRIMARY KEY, scenario TEXT NOT NULL,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP, config JSON NOT NULL);
   CREATE INDEX IF NOT EXISTS scenario_runs ON eval_runs(scenario,run_id);
   CREATE TABLE IF NOT EXISTS eval_results(
    run_id INTEGER REFERENCES eval_runs(run_id),case_id TEXT, arm TEXT CHECK(arm IN ('A','B')),
    sample JSON,raw_output TEXT,parsed TEXT,latency_ms REAL,input_tokens INTEGER,output_tokens INTEGER,
    cost_usd REAL,estimated INTEGER,passed INTEGER,metrics JSON,bad_case_tags JSON,details TEXT,
    judge JSON,note TEXT DEFAULT '',PRIMARY KEY(run_id,case_id,arm));
   """)

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.path, timeout=15)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            with db:
                yield db

    def save(self, scenario: str, config: Row, rows: list[Row]) -> int:
        with self.connection() as db:
            return self._insert_run(db, scenario, config, rows)

    def ensure_run(
        self, scenario: str, generate: Callable[[], tuple[Row, list[Row]]]
    ) -> None:
        """Serialize first-time initialization across sessions sharing this database."""
        query = "SELECT 1 FROM eval_runs WHERE scenario=? LIMIT 1"
        with self.connection() as db:
            if db.execute(query, (scenario,)).fetchone():
                return
            db.execute("BEGIN IMMEDIATE")
            if not db.execute(query, (scenario,)).fetchone():
                # Only short, offline work belongs inside this write transaction.
                config, rows = generate()
                self._insert_run(db, scenario, config, rows)

    @staticmethod
    def _insert_run(
        db: sqlite3.Connection, scenario: str, config: Row, rows: list[Row]
    ) -> int:
        rid = db.execute(
            "INSERT INTO eval_runs(scenario,config) VALUES (?,?)",
            (scenario, encode(config)),
        ).lastrowid
        assert rid is not None
        db.executemany(
            """INSERT INTO eval_results (
   run_id,case_id,arm,sample,raw_output,parsed,latency_ms,input_tokens,output_tokens,
   cost_usd,estimated,passed,metrics,bad_case_tags,details,judge,note) VALUES
   (:run_id,:case_id,:arm,:sample,:raw_output,:parsed,:latency_ms,:input_tokens,:output_tokens,
   :cost_usd,:estimated,:passed,:metrics,:bad_case_tags,:details,:judge,'')""",
            [
                dict(
                    r,
                    run_id=rid,
                    **{
                        k: encode(r[k])
                        for k in (
                            "sample",
                            "parsed",
                            "metrics",
                            "bad_case_tags",
                            "judge",
                        )
                    },
                )
                for r in rows
            ],
        )
        return rid

    def runs(self) -> list[Row]:
        with self.connection() as db:
            return [
                dict(r)
                for r in db.execute(
                    "SELECT run_id,scenario,created_at FROM eval_runs ORDER BY run_id DESC"
                )
            ]

    def read(self, rid: int) -> tuple[Row, list[Row]]:
        with self.connection() as db:
            run = db.execute(
                "SELECT * FROM eval_runs WHERE run_id=?", (rid,)
            ).fetchone()
            if not run:
                raise ValueError(f"实验不存在 {rid}")
            rows = [
                dict(r)
                for r in db.execute(
                    "SELECT * FROM eval_results WHERE run_id=? ORDER BY case_id,arm",
                    (rid,),
                )
            ]
            for r in rows:
                for k in ("sample", "parsed", "metrics", "bad_case_tags", "judge"):
                    if isinstance(r[k], str):
                        r[k] = json.loads(r[k])
            return {**run, "config": json.loads(run["config"])}, rows

    def annotate(self, rid: int, cid: str, arm: str, note: str) -> None:
        with self.connection() as db:
            if not db.execute(
                "UPDATE eval_results SET note=? WHERE run_id=? AND case_id=? AND arm=?",
                (note, rid, cid, arm),
            ).rowcount:
                raise ValueError("记录不存在")
