"""Observe new top-level OpenCode sessions without reading their prompts or replies."""
import json
import os
from pathlib import Path
import re
import sqlite3
from contextlib import closing


def sessions(since):
    path = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "opencode/opencode.db"
    if not path.is_file():
        return []
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True, timeout=0.2)) as conn:
        conn.row_factory = sqlite3.Row
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        rows = []
        if {"session", "message"} <= tables:
            rows.extend(legacy_sessions(conn, since))
        if "session_v2" in tables:
            # 2.x records the run lifecycle on the session itself. Message data
            # can include the user's full prompt, so leave it out of the query.
            rows.extend(conn.execute("""
                SELECT id, title, directory, model, agent, time_created, time_busy, time_idle, idle_outcome
                  FROM session_v2
                 WHERE parent_id IS NULL AND time_created>=? AND time_archived IS NULL
                   AND (time_busy IS NOT NULL OR time_idle IS NOT NULL)
            """, (since,)))
        return sorted(rows, key=lambda row: row["time_created"])


def legacy_sessions(conn, since):
    return conn.execute("""
        SELECT s.id, s.title, s.directory, s.model, s.agent, s.time_created, s.time_updated,
               json_extract(m.data,'$.role') AS role, json_extract(m.data,'$.finish') AS finish,
               json_extract(m.data,'$.time.completed') AS completed,
               json_extract(m.data,'$.modelID') AS actual_model, json_type(m.data,'$.error') AS error
          FROM session s JOIN message m ON m.id=(
            SELECT id FROM message WHERE session_id=s.id ORDER BY time_created DESC,id DESC LIMIT 1)
         WHERE s.parent_id IS NULL AND s.time_created>=? AND s.time_archived IS NULL
         ORDER BY s.time_created
        """, (since,)).fetchall()


def status(row):
    if "time_idle" in row.keys():
        busy, idle = row["time_busy"] or 0, row["time_idle"] or 0
        ended = idle > 0 and idle >= busy
        failed = ended and row["idle_outcome"] != "succeeded"
        return max(row["time_created"], busy, idle), ended, failed
    updated = max(row["time_updated"], row["completed"] or 0)
    failed = row["error"] not in (None, "null") or row["finish"] in ("error", "length", "content-filter")
    ended = failed or (row["role"] == "assistant" and row["completed"] and
                       row["finish"] not in (None, "tool-calls", "unknown"))
    return updated, ended, failed


def sync(db, clock, log):
    db.execute("INSERT OR IGNORE INTO config(key,value) VALUES ('observe_since',?)", (clock(),))
    since = db.execute("SELECT value FROM config WHERE key='observe_since'").fetchone()[0]
    for row in sessions(since):
        title = row["title"] or "OpenCode session"
        # Managed runs are owned by delegate.py, including the final verification step.
        if re.match(r"^OC-\d+ · ", title):
            continue
        start = row["time_created"]
        updated, ended, failed = status(row)
        existing = db.execute("SELECT id,state,updated FROM tasks WHERE source=?", (row["id"],)).fetchone()
        if existing and existing["updated"] >= updated:
            continue
        model = row["actual_model"] if "actual_model" in row.keys() else None
        if not model:
            try:
                model = (json.loads(row["model"] or "{}") or {}).get("id")
            except (ValueError, AttributeError):
                model = None
        model = {"deepseek-flash":"flash", "deepseek-v4-pro":"pro"}.get(model, model or "OpenCode")
        state = "review" if ended else "running"
        error = "Native OpenCode run stopped. Check the session in OpenCode." if failed else None
        if not existing:
            key = db.execute("""INSERT INTO tasks(title,project,model,edit,state,created,updated,source)
                       VALUES(?,?,?,?,?,?,?,?)""", (title[:120],Path(row["directory"]).name[:100] or "Workspace",
                       model,row["agent"]=="build",state,start,updated,row["id"])).lastrowid
            log(db, key, "Started in OpenCode",start)
        else:
            key = existing["id"]
        db.execute("""UPDATE tasks SET title=?,model=?,state=?,updated=?,started=?,finished=?,error=?
                      WHERE id=?""",(title[:120],model,state,updated,start,updated if ended else None,error,key))
        if ended and (not existing or existing["state"]!="review"):
            log(db,key,error or "OpenCode finished · ready for verification",updated)
        if existing and existing["state"] != "running" and not ended:
            log(db,key,"Resumed in OpenCode",updated)
