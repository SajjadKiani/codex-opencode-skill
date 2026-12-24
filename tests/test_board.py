"""Exercise the real SQLite transitions and loopback API in disposable directories."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.request import Request, urlopen
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "opencode/scripts"))
import board
import observe


class BoardTests(unittest.TestCase):
    def setUp(self):
        state = tempfile.TemporaryDirectory()
        self.addCleanup(state.cleanup)
        self.root = Path(state.name)
        env = patch.dict(os.environ, XDG_STATE_HOME=state.name, XDG_DATA_HOME=state.name)
        env.start()
        self.addCleanup(env.stop)
        with board.database() as db:
            self.key = board.create(db, "Check this", "Test", "flash")

    def test_single_owner(self):
        def take(_):
            try:
                with board.database() as db:
                    board.claim(db, self.key, "flash", False)
                    return True
            except ValueError:
                return False

        with ThreadPoolExecutor(8) as pool:
            self.assertEqual(sum(pool.map(take, range(8))), 1)
        with board.database() as db:
            self.assertEqual(board.get(db,self.key)["state"], "running")
            with self.assertRaises(ValueError):
                board.move(db, self.key, "done")
            board.finish(db, self.key)
            self.assertEqual(board.get(db,self.key)["state"], "review")
            board.move(db,self.key,"done","Eight concurrent claims checked")
            self.assertEqual(len(board.snapshot(db)["history"]),4)

    def test_access_and_failure(self):
        with board.database() as db:
            for model, edit in [("pro",False),("flash",True)]:
                with self.assertRaises(ValueError):
                    board.claim(db, self.key, model, edit)
            board.claim(db,self.key,"flash",False)
            board.finish(db,self.key,"Failed")
            with self.assertRaises(ValueError):
                board.move(db,self.key,"done")
            board.move(db,self.key,"queued")
            board.claim(db,self.key,"flash",False)
            with patch.object(os,"kill",side_effect=ProcessLookupError):
                row = board.snapshot(db)["tasks"][0]
                self.assertEqual(row["state"], "review")
                self.assertIn("unexpectedly", row["error"])

    def test_local_http_api(self):
        server = board.ThreadingHTTPServer(("127.0.0.1",0), board.BoardHandler)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.shutdown)
        url = f"http://127.0.0.1:{server.server_port}"

        def post(origin, **options):
            data = dict(title="Review tests", project="Test", edit=False, **options)
            req = Request(url+"/api/tasks", data=json.dumps(data).encode(),
                          headers={"Content-Type":"application/json","Origin":origin})
            with urlopen(req) as response:
                return json.load(response)
        with self.assertRaises(HTTPError) as bad:
            post("https://unrelated.example")
        self.assertEqual(bad.exception.code,403)
        bad.exception.close()
        self.assertEqual(post(url)["id"], 2)
        self.assertEqual(post(url, model="pro")["id"], 3)
        with urlopen(url+"/api/board") as response:
            tasks = {t["id"]: t["model"] for t in json.load(response)["tasks"]}
            self.assertEqual(tasks, {1: "flash", 2: "flash", 3: "pro"})

    def test_native_observation(self):
        folder=self.root/"opencode"
        folder.mkdir()
        fake=sqlite3.connect(folder/"opencode.db")
        self.addCleanup(fake.close)
        with fake:
            fake.executescript("""
              CREATE TABLE session (id,title,directory,model,agent,time_created,time_updated,parent_id,time_archived);
              CREATE TABLE message (id,session_id,time_created,data);
              INSERT INTO session VALUES (1,'Native','/tmp/demo','{}','build',10,11,NULL,NULL);
              INSERT INTO session VALUES (2,'OC-001 · Managed','/tmp/demo','{}','plan',10,11,NULL,NULL);
              INSERT INTO message VALUES (1,1,10,'{"role":"user"}');
              INSERT INTO message VALUES (2,2,10,'{"role":"user"}');
            """)
            with board.database() as db:
                observe.sync(db,lambda:9,board.log)
                self.assertEqual(len(board.snapshot(db)["tasks"]),2)
                self.assertEqual(board.get(db,2)["state"],"running")
                fake.execute("""INSERT INTO message VALUES (3,1,13,
                 '{"role":"assistant","modelID":"deepseek-flash","finish":"stop","time":{"completed":14}}')""")
                fake.commit()
                observe.sync(db,lambda:15,board.log)
                self.assertEqual(board.get(db,2)["state"],"review")
                board.move(db,2,"done")
                observe.sync(db,lambda:17,board.log)
                self.assertEqual(board.get(db,2)["state"],"done")

    def test_v2_observation_and_resume(self):
        folder = self.root / "opencode"
        folder.mkdir()
        native = sqlite3.connect(folder / "opencode.db")
        self.addCleanup(native.close)
        native.executescript("""
            CREATE TABLE session_v2 (id,title,directory,model,agent,time_created,time_busy,time_idle,
                                     idle_outcome,parent_id,time_archived);
            INSERT INTO session_v2 VALUES
              ('v2','Native','/tmp/demo','{"id":"deepseek-flash"}','build',10,11,NULL,NULL,NULL,NULL),
              ('managed','OC-004 · Managed','/tmp/demo',NULL,'plan',10,11,NULL,NULL,NULL,NULL),
              ('child','Child','/tmp/demo',NULL,'plan',10,11,NULL,NULL,'v2',NULL),
              ('archived','Old','/tmp/demo',NULL,'plan',10,11,NULL,NULL,NULL,12);
        """)
        with board.database() as db:
            observe.sync(db, lambda: 9, board.log)
            self.assertEqual(len(board.snapshot(db)["tasks"]), 2)
            card = board.get(db, 2)
            self.assertEqual((card["model"], card["edit"], card["state"]), ("flash", 1, "running"))
            native.executescript("""
                UPDATE session_v2 SET time_idle=13,idle_outcome='succeeded' WHERE id='v2';
                CREATE TABLE session (id,title,directory,model,agent,time_created,time_updated,parent_id,time_archived);
                CREATE TABLE message (id,session_id,time_created,data);
                INSERT INTO session VALUES ('old','Legacy','/tmp/demo','{}','plan',11,12,NULL,NULL);
                INSERT INTO message VALUES (1,'old',12,'{"role":"user"}');
            """)
            observe.sync(db, lambda: 14, board.log)
            self.assertEqual(board.get(db, 3)["source"], "old")
            self.assertEqual(board.get(db, 2)["state"], "review")
            self.assertIsNone(board.get(db, 2)["error"])
            native.executescript("UPDATE session_v2 SET time_busy=15 WHERE id='v2';")
            observe.sync(db, lambda: 16, board.log)
            self.assertEqual(board.get(db, 2)["state"], "running")
            native.executescript("UPDATE session_v2 SET time_idle=17,idle_outcome='failed' WHERE id='v2';")
            observe.sync(db, lambda: 18, board.log)
            self.assertEqual(board.get(db, 2)["state"], "review")
            self.assertTrue(board.get(db, 2)["error"])
            self.assertEqual(len(board.snapshot(db)["tasks"]), 3)
