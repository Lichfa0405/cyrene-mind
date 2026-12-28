import hashlib, http.client, json, os, sqlite3, sys, tempfile, threading, unittest, urllib.parse
from pathlib import Path
from urllib import request, error

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from aggregator import MatrixAggregator, DataSourceUnavailable
from server import make_server

def make_db(path, script):
    c = sqlite3.connect(path)
    c.executescript(script)
    c.commit()
    c.close()

MEM_SQL = """
CREATE TABLE event_stream(id INTEGER PRIMARY KEY,user_id TEXT,created_at REAL);
CREATE TABLE l0_profile(id INTEGER PRIMARY KEY,user_id TEXT,updated_at REAL);
CREATE TABLE l1_working(id INTEGER PRIMARY KEY,user_id TEXT,updated_at REAL);
CREATE TABLE l2_events(id INTEGER PRIMARY KEY,user_id TEXT,created_at REAL);
CREATE TABLE relationship_state(user_id TEXT,updated_at REAL);
CREATE TABLE tasks(id INTEGER PRIMARY KEY,user_id TEXT,status TEXT,updated_at REAL);
CREATE TABLE raw_logs(id INTEGER PRIMARY KEY,user_id TEXT,created_at REAL);
CREATE TABLE auto_facts(id INTEGER PRIMARY KEY,user_id TEXT,last_seen REAL);
CREATE TABLE embeddings(record_id INTEGER,record_type TEXT,updated_at REAL);
CREATE TABLE reflection_batches(batch_id INTEGER PRIMARY KEY,user_id TEXT,state TEXT,updated_at REAL);
CREATE TABLE reflection_work(owner TEXT,state TEXT);
CREATE TABLE reflection_control(owner TEXT,mode TEXT);
CREATE TABLE archive_batches(archive_id INTEGER PRIMARY KEY,user_id TEXT,state TEXT,created_at REAL);
INSERT INTO event_stream VALUES (1,'owner1',1000),(2,'owner1',2000),(3,'other',3000);
INSERT INTO l0_profile VALUES (1,'owner1',1100),(2,'other',1200);
INSERT INTO l1_working VALUES (1,'owner1',1300);
INSERT INTO l2_events VALUES (1,'owner1',1400);
INSERT INTO relationship_state VALUES ('owner1',1500);
INSERT INTO tasks VALUES (1,'owner1','active',1600),(2,'owner1','paused',1700),(3,'owner1','done',1800),(4,'other','done',1900);
INSERT INTO raw_logs VALUES (1,'owner1',2000);
INSERT INTO auto_facts VALUES (1,'owner1',2100);
INSERT INTO embeddings VALUES (1,'event',2200),(1,'l0',2200),(1,'l1',2200),(4,'event',2200);
INSERT INTO reflection_batches VALUES (1,'owner1','committed',2300),(2,'other','committed',2300);
INSERT INTO reflection_work VALUES ('owner1','idle'),('other','idle');
INSERT INTO reflection_control VALUES ('owner1','thinker_review');
INSERT INTO archive_batches VALUES (1,'owner1','committed',2400),(2,'other','committed',2400);
"""
CORE_SQL = """
CREATE TABLE memories(id INTEGER PRIMARY KEY,subject_id TEXT,kind TEXT,created_at TEXT,metadata_json TEXT);
CREATE TABLE events(id INTEGER PRIMARY KEY,subject_id TEXT,kind TEXT,created_at TEXT);
INSERT INTO memories VALUES (1,'owner1','episodic','2026-01-01T00:00:00Z','{}'),(2,'owner1','prospective','2026-01-02T00:00:00Z','{"confirmation":"explicit"}'),(3,'other','episodic','2026-01-03T00:00:00Z','{}');
INSERT INTO events VALUES (1,'owner1','chat','2026-01-04T00:00:00Z'),(2,'other','chat','2026-01-05T00:00:00Z');
"""
THINK_SQL = """
CREATE TABLE thinker_jobs(job_id TEXT PRIMARY KEY,owner TEXT,status TEXT,created_at TEXT);
CREATE TABLE thinker_runs(run_id TEXT PRIMARY KEY,owner TEXT,created_at TEXT);
CREATE TABLE thinker_job_attempts(job_id TEXT,attempt_no INTEGER);
INSERT INTO thinker_jobs VALUES ('j1','owner1','queued','2026-01-06T00:00:00Z'),('j2','other','queued','2026-01-06T00:00:00Z');
INSERT INTO thinker_runs VALUES ('r1','owner1','2026-01-07T00:00:00Z');
INSERT INTO thinker_job_attempts VALUES ('j1',1),('j2',1);
"""
PROJ_SQL = """
CREATE TABLE projects(id INTEGER PRIMARY KEY); CREATE TABLE state_versions(id INTEGER PRIMARY KEY);
INSERT INTO projects VALUES (1); INSERT INTO state_versions VALUES (1),(2);
"""

class BackendTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.db = root / "data"; self.db.mkdir()
        make_db(self.db / "cyrene_memory.db", MEM_SQL)
        make_db(self.db / "core.db", CORE_SQL)
        make_db(self.db / "thinker.db", THINK_SQL)
        make_db(self.db / "pilot_projects_qq_canary.db", PROJ_SQL)
        self.cfg = root / "prod.json"
        self.cfg.write_text(json.dumps({"owner_user_id": "owner1"}), encoding="utf-8")
        self.agg = MatrixAggregator(self.db, self.cfg, build_commit="test")
        self.server = make_server(host="127.0.0.1", port=0, static_dir=Path(__file__).resolve().parents[1] / "frontend",
                                  aggregator=self.agg, token="unit-test-token-123456", build_commit="test")
        self.port = self.server.server_address[1]
        self.agg.listen_port = self.port
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown(); self.server.server_close(); self.tmp.cleanup()

    def get(self, path, token=None, host=None, cookie=None):
        req = request.Request(f"http://127.0.0.1:{self.port}{path}")
        if token is not None: req.add_header("Authorization", "Bearer " + token)
        if cookie: req.add_header("Cookie", cookie)
        if host: req.add_header("Host", host)
        try:
            with request.urlopen(req, timeout=3) as r:
                return r.status, r.read().decode(), dict(r.headers)
        except error.HTTPError as e:
            return e.code, e.read().decode(), dict(e.headers)

    def test_aggregate_owner_only(self):
        o = self.agg.overview()
        self.assertTrue(o["ok"]); self.assertFalse(o["degraded"])
        self.assertEqual(o["memory"]["layers"]["l0"], 1)
        self.assertEqual(o["memory"]["streams"]["events"], 2)
        self.assertEqual(o["memory"]["streams"]["embeddings"], 3)  # only linked owner rows
        self.assertEqual(o["tasks"], {"active":1,"paused":1,"done":1,"other":0,"total":3,"latest_update":o["tasks"]["latest_update"]})
        self.assertEqual(o["reflection"]["mode"], "thinker_review")
        self.assertEqual(o["reflection"]["total"], 1); self.assertEqual(o["archives"]["total"], 1)
        self.assertEqual(o["core"]["memories"], 2); self.assertEqual(o["core"]["events"], 1)
        self.assertEqual(o["commitments"]["confirmed"], 1)
        self.assertEqual(o["thinker"]["archive_count"], 1); self.assertEqual(o["thinker"]["attempts"], 1)
        dumped = json.dumps(o)
        for forbidden in ("content", "metadata_json", "other-secret", "unit-test-token"):
            self.assertNotIn(forbidden, dumped)

    def login(self, token, *, browser_origin=False):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=3)
        body = urllib.parse.urlencode({"token": token})
        headers = {"Content-Type": "application/x-www-form-urlencoded", "Host": f"127.0.0.1:{self.port}"}
        if browser_origin:
            headers["Origin"] = "null"
            if browser_origin != "no-site":
                headers["Sec-Fetch-Site"] = "same-origin"
        c.request("POST", "/matrix/auth/login", body, headers)
        r = c.getresponse(); out_headers = {k.lower(): v for k, v in r.getheaders()}; data = r.read().decode(); c.close()
        # A mis-framed keep-alive response would leave the body as a second
        # request; assert this response is the expected login response.
        return r.status, out_headers, data

    def test_auth_host_and_no_body(self):
        status, body, _ = self.get("/matrix/api/overview")
        self.assertEqual(status, 401)
        status, _, _ = self.get("/matrix/api/overview", token="wrong-token-123456")
        self.assertEqual(status, 401)
        status, body, _ = self.get("/matrix/api/overview", token="unit-test-token-123456")
        self.assertEqual(status, 200)
        self.assertNotIn("content", body); self.assertNotIn("secret", body.lower())
        status, _, _ = self.get("/matrix/api/overview", token="unit-test-token-123456", host="evil.example")
        self.assertEqual(status, 403)
        # Unauthenticated page must be the standalone login document only.
        status, login_html, _ = self.get("/", host=f"127.0.0.1:{self.port}")
        self.assertEqual(status, 200); self.assertIn("登录只读矩阵", login_html)
        self.assertNotIn("昔涟的真实运行现场", login_html); self.assertNotIn("matrix.js", login_html); self.assertNotIn("snapshot.js", login_html)
        status, _, _ = self.get("/matrix.js")
        self.assertEqual(status, 401)
        status, _, _ = self.get("/snapshot.js")
        self.assertEqual(status, 401)
        # Wrong login is rejected; valid login sets an HttpOnly session cookie.
        status, headers, _ = self.login("wrong-token-123456")
        self.assertEqual(status, 401); self.assertNotIn("set-cookie", headers)
        status, headers, _ = self.login("unit-test-token-123456", browser_origin=True)
        self.assertEqual(status, 303); cookie = headers["set-cookie"].split(";", 1)[0]
        status, headers, _ = self.login("unit-test-token-123456", browser_origin="no-site")
        self.assertEqual(status, 303)
        status, _, _ = self.login("unit-test-token-123456", browser_origin=True)
        self.assertEqual(status, 303)
        self.assertIn("HttpOnly", headers["set-cookie"]); self.assertIn("SameSite=Strict", headers["set-cookie"])
        status, page, _ = self.get("/", cookie=cookie)
        self.assertEqual(status, 200); self.assertIn("matrix.js", page); self.assertNotIn("进入 Matrix", page)
        status, js, _ = self.get("/matrix.js", cookie=cookie)
        self.assertEqual(status, 200); self.assertNotIn("unit-test-token", js)
        status, body, _ = self.get("/matrix/api/overview", cookie=cookie)
        self.assertEqual(status, 200)
        status, _, _ = self.get("/matrix/api/overview?sql=select", token="unit-test-token-123456")
        self.assertEqual(status, 200)  # query strings are ignored, never evaluated
        status, _, _ = self.get("/matrix/api/nope", token="unit-test-token-123456")
        self.assertEqual(status, 404)
        req = request.Request(f"http://127.0.0.1:{self.port}/matrix/api/overview", method="POST")
        try: request.urlopen(req, timeout=3)
        except error.HTTPError as e: self.assertEqual(e.code, 405)
        # Logout revokes the server-side session.
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=3)
        c.request("POST", "/matrix/auth/logout", "", {"Cookie": cookie, "Host": f"127.0.0.1:{self.port}"})
        r = c.getresponse(); self.assertEqual(r.status, 303); r.read(); c.close()
        status, _, _ = self.get("/matrix/api/overview", cookie=cookie)
        self.assertEqual(status, 401)

    def test_readonly_no_writes(self):
        files = [self.db / n for n in ("cyrene_memory.db", "core.db", "thinker.db")]
        before = [hashlib.sha256(p.read_bytes()).hexdigest() for p in files]
        for _ in range(4):
            self.assertEqual(self.get("/matrix/api/overview", token="unit-test-token-123456")[0], 200)
        after = [hashlib.sha256(p.read_bytes()).hexdigest() for p in files]
        self.assertEqual(before, after)

    def test_degrade_and_source_failure(self):
        (self.db / "core.db").unlink()
        o = self.agg.overview()
        self.assertTrue(o["degraded"]); self.assertIn("core", o["unavailable"])
        self.assertEqual(o["core"], {"available":False,"memories":None,"memory_kinds":{},"events":None,"event_kinds":{},"latest_memory":None,"latest_event":None})
        self.assertFalse(o["commitments"]["available"])
        bad = self.tmp.name + "/missing"; bad_agg = MatrixAggregator(bad, self.cfg)
        with self.assertRaises(DataSourceUnavailable): bad_agg.memory()
        self.assertFalse(bad_agg.health()["ok"])

if __name__ == "__main__": unittest.main()
