"""SQLite persistence for site visits, photos, and customer signatures.

Uses Python's built-in sqlite3 in WAL mode so visits survive server restarts
and phone refreshes with zero external dependencies. Set VISITS_DB=:memory:
(or off) for isolated in-memory runs such as offline pytest.
"""

from __future__ import annotations

import json
import pathlib
import random
import sqlite3
import threading
import time

from . import engine

_DDL_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS visits (
        id TEXT PRIMARY KEY,
        title TEXT NOT NULL DEFAULT '',
        created REAL NOT NULL,
        updated REAL NOT NULL,
        language TEXT NOT NULL DEFAULT 'en',
        version INTEGER NOT NULL DEFAULT 0,
        schema_json TEXT NOT NULL,
        data_json TEXT NOT NULL,
        summary_json TEXT NOT NULL DEFAULT '{}'
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_visits_updated ON visits(updated DESC)",
    """
    CREATE TABLE IF NOT EXISTS visit_photos (
        visit_id TEXT NOT NULL,
        name TEXT NOT NULL,
        source TEXT NOT NULL,
        bytes BLOB NOT NULL,
        analysis_json TEXT,
        sort_idx INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (visit_id, name),
        FOREIGN KEY (visit_id) REFERENCES visits(id) ON DELETE CASCADE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS visit_signatures (
        visit_id TEXT NOT NULL,
        item_id TEXT NOT NULL,
        signer TEXT NOT NULL DEFAULT '',
        ts REAL NOT NULL,
        bytes BLOB NOT NULL,
        PRIMARY KEY (visit_id, item_id),
        FOREIGN KEY (visit_id) REFERENCES visits(id) ON DELETE CASCADE
    )
    """,
)


def _is_busy_error(exc: sqlite3.OperationalError) -> bool:
    msg = str(exc).lower()
    return "locked" in msg or "busy" in msg


def _retry_busy(fn, attempts: int = 25):
    """Retry SQLite busy/locked errors with short jittered backoff.

    PRAGMA journal_mode=WAL and DEFERRED->WRITE lock upgrades can return
    SQLITE_BUSY immediately under concurrent startup/writes even when
    busy_timeout is configured.
    """
    delay = 0.015
    for attempt in range(attempts):
        try:
            return fn()
        except sqlite3.OperationalError as exc:
            if not _is_busy_error(exc) or attempt == attempts - 1:
                raise
            time.sleep(delay + random.uniform(0, delay))
            delay = min(0.25, delay * 1.4)


def _visit_summary(v: engine.Visit) -> dict:
    counts = engine.status_counts(v)
    total = len(v.result.get("items") or {})
    done = counts.get("filled", 0) + counts.get("not possible", 0)
    return {
        "counts": counts,
        "total": total,
        "done": done,
        "photo_count": len(v.photos),
        "segment_count": len(v.segments),
        "signed": bool(v.signatures),
    }


class VisitStore:
    """Thread-safe SQLite write-through store for Visit records."""

    def __init__(self, path: str | pathlib.Path):
        raw = str(path or "").strip()
        self.enabled = raw.lower() not in ("", "off", "none", "false")
        self.path = raw
        self._lock = threading.RLock()
        self._conn: sqlite3.Connection | None = None
        if not self.enabled:
            return
        if raw != ":memory:":
            p = pathlib.Path(raw)
            p.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(raw, timeout=30.0, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA busy_timeout = 30000")
            self._conn.execute("PRAGMA foreign_keys = ON")
            if raw != ":memory:":
                def _enable_wal():
                    row = self._conn.execute("PRAGMA journal_mode").fetchone()
                    if not row or str(row[0]).lower() != "wal":
                        self._conn.execute("PRAGMA journal_mode = WAL")
                _retry_busy(_enable_wal)
            self._write_tx(lambda conn: [conn.execute(stmt) for stmt in _DDL_STATEMENTS])

    def _write_tx(self, fn):
        """Run a write transaction using BEGIN IMMEDIATE with busy-retry."""
        def _attempt():
            conn = self._conn
            if conn is None:
                return None
            conn.execute("BEGIN IMMEDIATE")
            try:
                res = fn(conn)
                conn.execute("COMMIT")
                return res
            except BaseException:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise

        with self._lock:
            return _retry_busy(_attempt)

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None

    def save(self, v: engine.Visit) -> None:
        if not self.enabled or self._conn is None:
            return
        v.updated = time.time()
        data = {
            "segments": v.segments,
            "transcript_answers": v.transcript_answers,
            "live_answers": v.live_answers,
            "transcript_risks": v.transcript_risks,
            "overrides": v.overrides,
            "skips": v.skips,
            "photo_slots": v.photo_slots,
            "blocks_off": sorted(v.blocks_off),
            "events": v.events[-200:],
            "progress": v.progress,
            "live_extracted_up_to": v.live_extracted_up_to,
        }
        summary = _visit_summary(v)
        def _do_save(conn: sqlite3.Connection) -> None:
            conn.execute(
                """
                INSERT INTO visits (id, title, created, updated, language, version, schema_json, data_json, summary_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    title = excluded.title,
                    updated = excluded.updated,
                    language = excluded.language,
                    version = excluded.version,
                    schema_json = excluded.schema_json,
                    data_json = excluded.data_json,
                    summary_json = excluded.summary_json
                """,
                (
                    v.id,
                    v.title,
                    v.created,
                    v.updated,
                    v.language,
                    v.version,
                    json.dumps(v.schema, ensure_ascii=False),
                    json.dumps(data, ensure_ascii=False),
                    json.dumps(summary, ensure_ascii=False),
                ),
            )
            # Sync photos without rewriting unchanged JPEG BLOBs on every fuse()
            keep_photos = list(v.photos.keys())
            if keep_photos:
                placeholders = ",".join("?" for _ in keep_photos)
                conn.execute(
                    f"DELETE FROM visit_photos WHERE visit_id = ? AND name NOT IN ({placeholders})",
                    (v.id, *keep_photos),
                )
            else:
                conn.execute("DELETE FROM visit_photos WHERE visit_id = ?", (v.id,))
            existing_photos = {
                r["name"]: (r["source"], r["analysis_json"], r["sort_idx"])
                for r in conn.execute(
                    "SELECT name, source, analysis_json, sort_idx FROM visit_photos WHERE visit_id = ?",
                    (v.id,),
                )
            }
            for idx, (name, p) in enumerate(v.photos.items()):
                analysis_json = json.dumps(p["analysis"], ensure_ascii=False) if p.get("analysis") is not None else None
                prev_meta = existing_photos.get(name)
                if prev_meta is None:
                    conn.execute(
                        """
                        INSERT INTO visit_photos (visit_id, name, source, bytes, analysis_json, sort_idx)
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (v.id, name, p["source"], sqlite3.Binary(p["bytes"]), analysis_json, idx),
                    )
                elif prev_meta != (p["source"], analysis_json, idx):
                    conn.execute(
                        """
                        UPDATE visit_photos
                        SET source = ?, analysis_json = ?, sort_idx = ?
                        WHERE visit_id = ? AND name = ?
                        """,
                        (p["source"], analysis_json, idx, v.id, name),
                    )

            # Sync signatures without rewriting unchanged PNG BLOBs
            keep_sigs = list(v.signatures.keys())
            if keep_sigs:
                placeholders = ",".join("?" for _ in keep_sigs)
                conn.execute(
                    f"DELETE FROM visit_signatures WHERE visit_id = ? AND item_id NOT IN ({placeholders})",
                    (v.id, *keep_sigs),
                )
            else:
                conn.execute("DELETE FROM visit_signatures WHERE visit_id = ?", (v.id,))
            existing_sigs = {
                r["item_id"]: (r["signer"], r["ts"])
                for r in conn.execute(
                    "SELECT item_id, signer, ts FROM visit_signatures WHERE visit_id = ?",
                    (v.id,),
                )
            }
            for item_id, sig in v.signatures.items():
                sig_key = (sig.get("signer", ""), sig["ts"])
                if existing_sigs.get(item_id) == sig_key:
                    continue
                conn.execute(
                    """
                    INSERT INTO visit_signatures (visit_id, item_id, signer, ts, bytes)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(visit_id, item_id) DO UPDATE SET
                        signer = excluded.signer,
                        ts = excluded.ts,
                        bytes = excluded.bytes
                    """,
                    (v.id, item_id, sig.get("signer", ""), sig["ts"], sqlite3.Binary(sig["bytes"])),
                )

        self._write_tx(_do_save)

    def load(self, visit_id: str) -> engine.Visit | None:
        if not self.enabled or self._conn is None:
            return None
        with self._lock:
            row = self._conn.execute("SELECT * FROM visits WHERE id = ?", (visit_id,)).fetchone()
            if row is None:
                return None
            photo_rows = self._conn.execute(
                "SELECT name, source, bytes, analysis_json FROM visit_photos WHERE visit_id = ? ORDER BY sort_idx ASC",
                (visit_id,),
            ).fetchall()
            sig_rows = self._conn.execute(
                "SELECT item_id, signer, ts, bytes FROM visit_signatures WHERE visit_id = ?",
                (visit_id,),
            ).fetchall()

        data = json.loads(row["data_json"])
        prog = data.get("progress") or {"stage": "idle", "done": 0, "total": 0}
        if prog.get("stage") == "photos":
            prog = {"stage": "done", "done": prog.get("total", 0), "total": prog.get("total", 0)}

        v = engine.Visit(
            schema=json.loads(row["schema_json"]),
            id=row["id"],
            title=row["title"] or "",
            created=row["created"],
            updated=row["updated"],
            segments=data.get("segments") or [],
            transcript_answers=data.get("transcript_answers") or [],
            live_answers=data.get("live_answers") or [],
            transcript_risks=data.get("transcript_risks") or [],
            overrides=data.get("overrides") or {},
            skips=data.get("skips") or {},
            photo_slots=data.get("photo_slots") or {},
            blocks_off=set(data.get("blocks_off") or []),
            language=row["language"] or "en",
            progress=prog,
            events=data.get("events") or [],
            version=max(0, int(row["version"]) - 1),  # fuse() increments version back to stored version
            live_extracted_up_to=int(data.get("live_extracted_up_to", -1)),
        )
        for pr in photo_rows:
            v.photos[pr["name"]] = {
                "bytes": bytes(pr["bytes"]),
                "source": pr["source"],
                "analysis": json.loads(pr["analysis_json"]) if pr["analysis_json"] else None,
            }
        for sr in sig_rows:
            v.signatures[sr["item_id"]] = {
                "bytes": bytes(sr["bytes"]),
                "signer": sr["signer"] or "",
                "ts": sr["ts"],
            }
        engine.fuse(v)
        return v

    def list_summaries(self, limit: int = 100) -> list[dict]:
        if not self.enabled or self._conn is None:
            return []
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, title, created, updated, language, version, summary_json FROM visits ORDER BY updated DESC LIMIT ?",
                (limit,),
            ).fetchall()
        out = []
        for r in rows:
            s = json.loads(r["summary_json"] or "{}")
            out.append({
                "id": r["id"],
                "title": r["title"] or "",
                "created": r["created"],
                "updated": r["updated"],
                "language": r["language"] or "en",
                "version": r["version"],
                "counts": s.get("counts") or {},
                "total": s.get("total", 0),
                "done": s.get("done", 0),
                "photo_count": s.get("photo_count", 0),
                "segment_count": s.get("segment_count", 0),
                "signed": bool(s.get("signed")),
            })
        return out

    def delete(self, visit_id: str) -> bool:
        if not self.enabled or self._conn is None:
            return False
        return bool(self._write_tx(lambda conn: conn.execute("DELETE FROM visits WHERE id = ?", (visit_id,)).rowcount > 0))

    def prune(self, max_visits: int, keep_ids: set[str] | None = None) -> None:
        if not self.enabled or self._conn is None or max_visits <= 0:
            return
        keep = keep_ids or set()

        def _do_prune(conn: sqlite3.Connection) -> None:
            rows = conn.execute("SELECT id FROM visits ORDER BY updated DESC").fetchall()
            excess = [r["id"] for r in rows[max_visits:] if r["id"] not in keep]
            if excess:
                placeholders = ",".join("?" for _ in excess)
                conn.execute(f"DELETE FROM visits WHERE id IN ({placeholders})", excess)

        self._write_tx(_do_prune)

    def clear(self) -> None:
        if not self.enabled or self._conn is None:
            return
        self._write_tx(lambda conn: conn.execute("DELETE FROM visits"))
