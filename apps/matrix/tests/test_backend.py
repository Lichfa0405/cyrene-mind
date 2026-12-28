import hashlib, http.client, json, os, shutil, sqlite3, sys, tempfile, threading, unittest, urllib.parse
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
INSERT INTO memories VALUES (1,'owner1','episodic','2026-01-01T00:00:00Z','{}'),(2,'owner1','prospective','2026-01-02T00:00:00Z','{"confirmation":"explicit"}'),(3,'other','episodic','2026-01-03T00:00:00Z','{}'),(4,'local','episodic','2026-01-06T00:00:00Z','{}');
INSERT INTO events VALUES (1,'owner1','chat','2026-01-04T00:00:00Z'),(2,'other','chat','2026-01-05T00:00:00Z'),(3,'local','chat','2026-01-07T00:00:00Z');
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
PROJ_SCOPED_SQL = """
CREATE TABLE projects(project_key TEXT PRIMARY KEY,owner_namespace TEXT,owner_account TEXT,project_id TEXT,label TEXT);
CREATE TABLE binding_events(binding_id TEXT PRIMARY KEY,namespace TEXT,account TEXT,session_id TEXT,project_key TEXT,created_at REAL);
CREATE TABLE state_versions(project_key TEXT,revision INTEGER,writer_binding_id TEXT,progress TEXT,created_at REAL);
INSERT INTO projects VALUES ('p1','ns1','owner1','pid1','owner project'),('p2','ns1','other','pid2','other project'),('p3','ns2','owner1','pid3','other namespace');
INSERT INTO binding_events VALUES ('b1','ns1','owner1','s1','p1',1),('b2','ns1','other','s2','p2',1),('b3','ns2','owner1','s3','p3',1),('b4','ns1','other','s4','p1',1);
INSERT INTO state_versions VALUES ('p1',1,'b1','secret-progress',1),('p1',2,'b4','other-progress',2),('p2',1,'b2','other-progress',1),('p3',1,'b3','other-progress',1);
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
        self.cfg.write_text(json.dumps({"owner_user_id": "owner1", "subject_id": "owner1"}), encoding="utf-8")
        self.agg = MatrixAggregator(self.db, self.cfg, build_commit="test")
        self.server = make_server(host="127.0.0.1", port=0, static_dir=Path(__file__).resolve().parents[1] / "frontend",
                                  aggregator=self.agg, token="unit-test-token-123456", build_commit="test")
        self.server.secure_cookie = False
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
        self.assertTrue(o["ok"]); self.assertNotIn("projects", o["unavailable"])
        self.assertFalse(o["degraded"])
        self.assertFalse(o["projects"]["available"])
        self.assertEqual(o["projects"]["status"], "not_configured")
        self.assertIsNone(o["projects"]["projects"]); self.assertIsNone(o["projects"]["state_versions"])
        self.assertEqual(o["projects"]["reason"], "not_configured")
        h = self.agg.health()
        self.assertFalse(h["degraded"])
        self.assertEqual(h["sources"]["projects"], "not_configured")
        self.assertEqual(h["sources"]["core"], "ok"); self.assertEqual(h["sources"]["thinker"], "ok")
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

    def login(self, token, *, browser_origin=False, extra_headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=3)
        body = urllib.parse.urlencode({"token": token})
        headers = {"Content-Type": "application/x-www-form-urlencoded", "Host": f"127.0.0.1:{self.port}"}
        if browser_origin:
            headers["Origin"] = "null"
            if browser_origin != "no-site":
                headers["Sec-Fetch-Site"] = "same-origin"
        headers.update(extra_headers or {})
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

    def test_secure_cookie_ignores_unverified_proxy_header(self):
        status, headers, _ = self.login("unit-test-token-123456",
                                        extra_headers={"X-Forwarded-Proto": "https"})
        self.assertEqual(status, 303)
        self.assertIn("HttpOnly", headers["set-cookie"])
        self.assertIn("SameSite=Strict", headers["set-cookie"])
        self.assertNotIn("; Secure", headers["set-cookie"])
        self.server.secure_cookie = True
        status, headers, _ = self.login("unit-test-token-123456")
        self.assertEqual(status, 303)
        self.assertIn("; Secure", headers["set-cookie"])
        self.server.secure_cookie = False

    def test_token_rotation_revokes_sessions(self):
        token_file = self.tmp.name and (Path(self.tmp.name) / "token")
        token_file.write_text("unit-test-token-123456\n", encoding="utf-8")
        self.server.token_file = token_file
        status, headers, _ = self.login("unit-test-token-123456")
        self.assertEqual(status, 303); cookie = headers["set-cookie"].split(";", 1)[0]
        self.assertEqual(self.get("/matrix/api/overview", cookie=cookie)[0], 200)
        token_file.write_text("rotated-token-abcdef123456\n", encoding="utf-8")
        self.assertEqual(self.get("/matrix/api/overview", cookie=cookie)[0], 401)
        self.assertEqual(self.get("/matrix/api/overview", token="unit-test-token-123456")[0], 401)
        self.assertEqual(self.get("/matrix/api/overview", token="rotated-token-abcdef123456")[0], 200)
        self.assertEqual(self.login("unit-test-token-123456")[0], 401)
        status, headers, _ = self.login("rotated-token-abcdef123456")
        self.assertEqual(status, 303)

    def test_logout_all_and_logout_requires_auth(self):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=3)
        c.request("POST", "/matrix/auth/logout-all", "", {"Host": f"127.0.0.1:{self.port}"})
        r = c.getresponse(); self.assertEqual(r.status, 401); r.read(); c.close()
        cookies = []
        for _ in range(2):
            status, headers, _ = self.login("unit-test-token-123456")
            self.assertEqual(status, 303); cookies.append(headers["set-cookie"].split(";", 1)[0])
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=3)
        c.request("POST", "/matrix/auth/logout-all", "", {"Cookie": cookies[0], "Host": f"127.0.0.1:{self.port}"})
        r = c.getresponse(); self.assertEqual(r.status, 303); r.read(); c.close()
        for cookie in cookies:
            self.assertEqual(self.get("/matrix/api/overview", cookie=cookie)[0], 401)

    def test_projects_ownership_isolation_and_missing_authorization(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); db = root / "data"; db.mkdir()
            make_db(db / "pilot_projects_qq_canary.db", PROJ_SCOPED_SQL)
            cfg = root / "prod.json"
            cfg.write_text(json.dumps({"owner_user_id": "owner1", "pilot_owner_namespace": "ns1"}), encoding="utf-8")
            agg = MatrixAggregator(db, cfg)
            p = agg._projects_source()
            self.assertTrue(p["available"])
            self.assertEqual((p["projects"], p["state_versions"]), (1, 1))
            self.assertNotIn("secret-progress", json.dumps(p))
            # Missing namespace authorization -> unavailable, never global counts.
            cfg.write_text(json.dumps({"owner_user_id": "owner1", "subject_id": "owner1"}), encoding="utf-8")
            agg2 = MatrixAggregator(db, cfg)
            p2 = agg2._projects_source()
            self.assertFalse(p2["available"])
            self.assertEqual(p2["status"], "not_configured")
            self.assertIsNone(p2["projects"]); self.assertIsNone(p2["state_versions"])
            self.assertEqual(p2["reason"], "not_configured")
            # Missing owner authorization cannot construct an aggregator.
            cfg.write_text(json.dumps({"pilot_owner_namespace": "ns1"}), encoding="utf-8")
            with self.assertRaises(ValueError): MatrixAggregator(db, cfg)

    def test_health_overview_status_consistency(self):
        def check(agg, project_status, degraded, counts=None):
            h = agg.health(); o = agg.overview()
            self.assertEqual(h["sources"]["projects"], project_status)
            self.assertEqual(h["degraded"], degraded)
            self.assertEqual(o["degraded"], degraded)
            self.assertEqual(o["projects"]["status"], project_status)
            self.assertEqual("projects" in o["unavailable"], project_status == "unavailable")
            if counts is not None:
                self.assertEqual((o["projects"]["projects"], o["projects"]["state_versions"]), counts)
        # 1) unconfigured optional module: not_configured, no global degradation
        check(self.agg, "not_configured", False, (None, None))
        # helper: copy base DBs to independent temp dir
        def configured_agg(pilot_sql):
            td = tempfile.TemporaryDirectory(); root = Path(td.name); db = root / "data"; db.mkdir()
            for fn in ("cyrene_memory.db", "core.db", "thinker.db"):
                shutil.copy2(self.db / fn, db / fn)
            make_db(db / "pilot_projects_qq_canary.db", pilot_sql)
            cfg = root / "prod.json"
            cfg.write_text(json.dumps({"owner_user_id": "owner1", "subject_id": "owner1", "pilot_owner_namespace": "ns1"}), encoding="utf-8")
            agg = MatrixAggregator(db, cfg)
            return td, agg
        # 2) configured and healthy, zero business records is normal (counts 0)
        empty_sql = PROJ_SCOPED_SQL.split("INSERT INTO projects")[0]
        td, agg0 = configured_agg(empty_sql)
        try:
            check(agg0, "ok", False, (0, 0))
            self.assertFalse(agg0.health()["degraded"]); self.assertFalse(agg0.overview()["degraded"])
        finally: td.cleanup()
        # 3) configured but unavailable -> both health and overview degrade
        td, aggb = configured_agg(PROJ_SQL)
        try:
            check(aggb, "unavailable", True, (None, None))
            self.assertIn("projects", aggb.overview()["unavailable"])
            self.assertTrue(aggb.health()["degraded"])
        finally: td.cleanup()

    def test_core_subject_mapping(self):
        cfg = Path(self.tmp.name) / "prod_subject.json"
        def core_for(settings):
            cfg.write_text(json.dumps({"owner_user_id": "owner1", **settings}), encoding="utf-8")
            return MatrixAggregator(self.db, cfg)
        # Explicit subject_id different from owner; other subjects must be excluded.
        agg = core_for({"subject_id": "other"})
        c = agg._core_source()
        self.assertEqual((c["memories"], c["events"], c["commitments"]["confirmed"]), (1, 1, 0))
        # Owner and subject differ, owner's rows are not counted.
        self.assertNotEqual(agg.owner, agg.subject)
        # Multiple subjects exist; only the selected subject is counted.
        self.assertEqual((agg._core_source()["memories"], agg._core_source()["events"]), (1, 1))
        # Owner == subject1 baseline.
        self.assertEqual((self.agg._core_source()["memories"], self.agg._core_source()["events"]), (2, 1))
        # Missing key uses the Memory host default "local" (never owner).
        agg_missing = core_for({})
        self.assertEqual(agg_missing.subject, "local")
        c = agg_missing._core_source()
        self.assertEqual((c["memories"], c["events"]), (1, 1))
        # Invalid mappings: empty string, null, non-string => Core unavailable.
        for bad in ("", None, 123, ["owner1"], {"id": "owner1"}):
            a = core_for({"subject_id": bad})
            self.assertIsNone(a.subject)
            with self.assertRaises(DataSourceUnavailable):
                a._core_source()
            o = a.overview()
            self.assertFalse(o["core"]["available"])
            self.assertIn("core", o["unavailable"])

    def test_token_file_missing_unreadable_invalid_do_not_revoke_and_emergency_file(self):
        root = Path(self.tmp.name)
        token_file = root / "token"; token_file.write_text("unit-test-token-123456\n", encoding="utf-8")
        revoke_file = root / "token.revoke"
        self.server.token_file = token_file; self.server.revoke_file = revoke_file
        status, headers, _ = self.login("unit-test-token-123456")
        self.assertEqual(status, 303); cookie = headers["set-cookie"].split(";", 1)[0]
        # Deleted token file: existing sessions and in-memory token remain valid.
        token_file.unlink()
        self.assertEqual(self.get("/matrix/api/overview", cookie=cookie)[0], 200)
        self.assertEqual(self.get("/matrix/api/overview", token="unit-test-token-123456")[0], 200)
        # Short/invalid content: no implicit rotation, no revocation.
        token_file.write_text("short\n", encoding="utf-8")
        self.assertEqual(self.get("/matrix/api/overview", cookie=cookie)[0], 200)
        self.assertEqual(self.login("unit-test-token-123456")[0], 303)
        # Unreadable token path (directory): still no implicit revocation.
        token_file.unlink(); token_file.mkdir()
        self.assertEqual(self.get("/matrix/api/overview", cookie=cookie)[0], 200)
        self.assertEqual(self.login("unit-test-token-123456")[0], 303)
        token_file.rmdir()
        # Explicit emergency revoke sentinel: blocks cookie, Bearer and login.
        revoke_file.write_text("revoke\n", encoding="utf-8")
        status, body, _ = self.get("/matrix/api/overview", cookie=cookie)
        self.assertEqual(status, 403); self.assertIn("auth_revoked", body)
        self.assertEqual(self.get("/matrix/api/overview", token="unit-test-token-123456")[0], 403)
        self.assertEqual(self.login("unit-test-token-123456")[0], 403)
        # Removing sentinel unblocks login, but old sessions stay revoked.
        revoke_file.unlink()
        self.assertEqual(self.get("/matrix/api/overview", cookie=cookie)[0], 401)
        status, headers, _ = self.login("unit-test-token-123456")
        self.assertEqual(status, 303)
        self.assertEqual(self.get("/matrix/api/overview", token="unit-test-token-123456")[0], 200)

    def test_readonly_no_writes(self):
        files = [self.db / n for n in ("cyrene_memory.db", "core.db", "thinker.db", "pilot_projects_qq_canary.db")]
        before = [hashlib.sha256(p.read_bytes()).hexdigest() for p in files]
        for _ in range(4):
            self.assertEqual(self.get("/matrix/api/overview", token="unit-test-token-123456")[0], 200)
        after = [hashlib.sha256(p.read_bytes()).hexdigest() for p in files]
        self.assertEqual(before, after)

    def test_degrade_and_source_failure(self):
        (self.db / "core.db").unlink()
        o = self.agg.overview()
        self.assertTrue(o["degraded"]); self.assertIn("core", o["unavailable"])
        h = self.agg.health()
        self.assertTrue(h["degraded"]); self.assertEqual(h["sources"]["core"], "unavailable")
        self.assertEqual(h["sources"]["projects"], "not_configured")
        self.assertEqual(o["core"], {"available":False,"memories":None,"memory_kinds":{},"events":None,"event_kinds":{},"latest_memory":None,"latest_event":None})
        self.assertFalse(o["commitments"]["available"])
        bad = self.tmp.name + "/missing"; bad_agg = MatrixAggregator(bad, self.cfg)
        with self.assertRaises(DataSourceUnavailable): bad_agg.memory()
        self.assertFalse(bad_agg.health()["ok"])

if __name__ == "__main__": unittest.main()
