#!/usr/bin/env python3
"""Local Kanban storage and loopback-only viewer for OpenCode delegations."""
import argparse
import contextlib
import json
import os
from pathlib import Path
import sqlite3
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = Path(__file__).resolve().parents[1] / "board"
STATES = ("queued", "running", "review", "done")
DEFAULT_MODEL = "flash"
MODELS = (DEFAULT_MODEL, "pro")
PORT = 8757


def now():
    return int(time.time() * 1000)


@contextlib.contextmanager
def database():
    folder = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "codex-opencode"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    with contextlib.closing(sqlite3.connect(folder / "board.db", timeout=10)) as db:
        db.row_factory = sqlite3.Row
        db.executescript("""
            CREATE TABLE IF NOT EXISTS tasks (
              id INTEGER PRIMARY KEY, title TEXT NOT NULL, project TEXT NOT NULL, model TEXT NOT NULL,
              edit INTEGER NOT NULL, state TEXT NOT NULL, created INTEGER NOT NULL, updated INTEGER NOT NULL,
              started INTEGER, finished INTEGER, owner INTEGER, error TEXT, notes TEXT, source TEXT UNIQUE
            );
            CREATE TABLE IF NOT EXISTS history (
              id INTEGER PRIMARY KEY, task INTEGER REFERENCES tasks(id), stamp INTEGER, message TEXT
            );
            CREATE TABLE IF NOT EXISTS config (key TEXT PRIMARY KEY, value INTEGER);
        """)
        with db:
            db.execute("BEGIN IMMEDIATE")
            yield db


def clean(value, length=120, required=True):
    if not isinstance(value, str) or len(value.strip()) > length or (required and not value.strip()):
        raise ValueError(f"Enter valid text up to {length} characters.")
    return value.strip()


def get(db, key):
    row = db.execute("SELECT * FROM tasks WHERE id=?", (key,)).fetchone()
    if row is None:
        raise ValueError("Unknown task.")
    return dict(row)


def log(db, key, message, stamp=None):
    db.execute("INSERT INTO history(task,stamp,message) VALUES(?,?,?)", (key, stamp or now(), message))


def create(db, title, project, model, edit=False, notes="", stamp=None, source=None):
    if model not in MODELS or not isinstance(edit, bool):
        raise ValueError("Choose Flash or Pro and a valid access mode.")
    stamp = stamp or now()
    key = db.execute("""INSERT INTO tasks(title,project,model,edit,state,created,updated,notes,source)
                        VALUES (?,?,?,?,'queued',?,?,?,?)""",
                     (clean(title), clean(project, 100), model, edit, stamp, stamp,
                      clean(notes, 2000, False), source)).lastrowid
    log(db, key, "Assigned to DeepSeek " + ("V4 Pro" if model == "pro" else "Flash"), stamp)
    return key


def claim(db, key, model, edit):
    task = get(db, key)
    if task["state"] != "queued" or task["source"]:
        raise ValueError("This task is not available in the queue.")
    if model != task["model"] or bool(task["edit"]) != edit:
        raise ValueError("Match the card's model and edit permission before running.")
    t = now()
    db.execute("""UPDATE tasks SET state='running',owner=?,updated=?,started=?,finished=NULL,error=NULL
                  WHERE id=?""", (os.getpid(), t, t, key))
    log(db, key, "OpenCode started " + ("an edit" if edit else "a read-only run"), t)
    return task["title"]


def finish(db, key, error=None):
    t = now()
    result = db.execute("""UPDATE tasks SET state='review',owner=NULL,updated=?,finished=?,error=?
                           WHERE id=? AND state='running' AND owner=?""",
                        (t, t, error, key, os.getpid()))
    if result.rowcount:
        log(db, key, error or "OpenCode finished · ready for verification", t)


def move(db, key, state, note=""):
    task = get(db, key)
    current = task["state"]
    allowed = {"review": {"done", "queued"}, "done": {"review"}, "queued": {"archived"},
               "archived": {"queued"}}
    if state not in allowed.get(current, set()) or (task["source"] and state == "queued"):
        raise ValueError("This move is unavailable. Refresh the board.")
    if task["error"] and state == "done" and not task["source"]:
        raise ValueError("Requeue and verify this failed run first.")
    t = now()
    db.execute("UPDATE tasks SET state=?,updated=?,error=NULL WHERE id=?", (state, t, key))
    message = {"done":"Verified and marked done", "review":"Reopened for review",
               "queued":"Returned to queue", "archived":"Archived"}[state]
    log(db, key, message + (" · " + clean(note, 400) if note else ""), t)


def recover(db):
    for row in db.execute("SELECT id,owner FROM tasks WHERE owner IS NOT NULL AND state='running'"):
        try:
            os.kill(row["owner"], 0)
        except ProcessLookupError:
            t = now()
            msg = "Runner stopped unexpectedly. Check for partial work."
            db.execute("UPDATE tasks SET state='review',owner=NULL,updated=?,finished=?,error=? WHERE id=?",
                       (t, t, msg, row["id"]))
            log(db, row["id"], msg, t)
        except PermissionError:
            pass


def snapshot(db):
    recover(db)
    tasks = [dict(r) for r in db.execute("SELECT * FROM tasks WHERE state!='archived' ORDER BY updated DESC,id DESC")]
    for row in tasks:
        row.pop("owner")
    history = [dict(r) for r in db.execute("""SELECT h.* FROM history h JOIN tasks t ON t.id=h.task
             WHERE t.state!='archived' ORDER BY stamp DESC,h.id DESC""")]
    return dict(tasks=tasks, history=history)


class BoardHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def respond(self, body, mime="application/json", status=200):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def valid(self):
        return self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}"

    def do_GET(self):
        if not self.valid():
            return self.respond({}, status=403)
        if self.path == "/api/board":
            with database() as db:
                data = snapshot(db)
            return self.respond(data)
        files = {"/": ("index.html","text/html"), "/app.js": ("app.js","text/javascript"),
                 "/board.css": ("board.css","text/css"), "/mark.svg": ("mark.svg","image/svg+xml")}
        if self.path not in files:
            return self.respond({}, status=404)
        name, mime = files[self.path]
        self.respond((ROOT / name).read_bytes(), mime)

    def do_POST(self):
        if (not self.valid() or self.headers.get("Origin") != "http://" + self.headers["Host"]
                or self.headers.get_content_type() != "application/json"):
            return self.respond({}, status=403)
        try:
            length = int(self.headers.get("Content-Length", 0))
            if not 0 < length <= 16000:
                raise ValueError("Invalid request length.")
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict):
                raise ValueError("Expected an object.")
            with database() as db:
                if self.path == "/api/tasks":
                    key = create(db, data["title"], data["project"], data.get("model", DEFAULT_MODEL),
                                 data["edit"], data.get("notes",""))
                elif self.path == "/api/move":
                    key = int(data["id"])
                    move(db, key, data["state"])
                else:
                    return self.respond({}, status=404)
            self.respond({"id": key})
        except (ValueError, KeyError, TypeError, OverflowError) as exc:
            self.respond({"error": str(exc)}, status=400)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action",required=True)
    server = sub.add_parser("serve")
    server.add_argument("--port", default=PORT, type=int)
    server.add_argument("--observe", action="store_true", help="Track new native OpenCode sessions")
    sub.add_parser("list")
    add = sub.add_parser("add")
    add.add_argument("title")
    add.add_argument("--project", required=True)
    add.add_argument("--model", choices=MODELS, default=DEFAULT_MODEL,
                     help="Default: DeepSeek V4.1 Flash 1214. Use pro for DeepSeek V4 Pro.")
    add.add_argument("--edit", action="store_true")
    for action in ("show","done","requeue","reopen"):
        p = sub.add_parser(action)
        p.add_argument("id",type=int)
        if action == "done":
            p.add_argument("--note",default="")
    a = parser.parse_args()
    if a.action == "serve":
        with ThreadingHTTPServer(("127.0.0.1", a.port), BoardHandler) as http:
            if a.observe:
                import observe
                import threading

                def watch():
                    while True:
                        try:
                            with database() as db:
                                observe.sync(db, now, log)
                        except sqlite3.Error:
                            print("Could not inspect native OpenCode sessions.", flush=True)
                        time.sleep(2)

                threading.Thread(target=watch, daemon=True).start()
            print(f"http://127.0.0.1:{http.server_port}", flush=True)
            http.serve_forever()
        return
    with database() as db:
        recover(db)
        if a.action == "add":
            print(create(db, a.title, a.project, a.model, a.edit))
        elif a.action == "list":
            for t in snapshot(db)["tasks"]:
                print(f"OC-{t['id']:03} {t['state']:8} {t['model']:5} {t['project']} · {t['title']}")
        elif a.action == "show":
            print(json.dumps(get(db, a.id), ensure_ascii=False))
        else:
            move(db, a.id, {"done":"done","requeue":"queued","reopen":"review"}[a.action],
                 getattr(a,"note",""))
            print(get(db,a.id)["state"])


if __name__ == "__main__":
    try:
        main()
    except ValueError as exc:
        raise SystemExit(str(exc))
