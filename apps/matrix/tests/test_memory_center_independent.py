"""Independent HTTP acceptance with synthetic Memory schema, frozen before implementation."""
import contextlib
import hashlib
import http.client
import io
import json
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from aggregator import MatrixAggregator
from server import make_server

TOKEN = "synthetic-matrix-token-000001"
OWNER = "Matrix-Owner"
FOREIGN = "matrix-owner"
BASE = "/matrix/api/memory-center"
START = 1767225600.0  # 2026-01-01 UTC
UNSAFE = '<img src=x onerror=alert(1)> & <script>alert(3)</script>'
OWN_MARKER = "owner-fixture-marker"
FOREIGN_MARKER = "foreign-fixture-marker"

# Public deployed source structure from storage.py at 183e52b, with NOCASE
# owner columns as deliberate legacy/collation adversarial fixture.
SCHEMA = """
CREATE TABLE event_stream(id INTEGER PRIMARY KEY,session TEXT,user_id TEXT COLLATE NOCASE,kind TEXT,role TEXT,content TEXT,sha256 TEXT,ref TEXT,source TEXT,created_at REAL);
CREATE TABLE l0_profile(id INTEGER PRIMARY KEY,user_id TEXT COLLATE NOCASE,category TEXT,key TEXT,value TEXT,confidence REAL,created_at REAL,updated_at REAL);
CREATE TABLE l1_working(id INTEGER PRIMARY KEY,user_id TEXT COLLATE NOCASE,key TEXT,value TEXT,updated_at REAL);
CREATE TABLE l2_events(id INTEGER PRIMARY KEY,user_id TEXT COLLATE NOCASE,event_time REAL,content TEXT,entities TEXT,sentiment TEXT,tags TEXT,importance REAL,created_at REAL,emotion_note TEXT);
CREATE TABLE raw_logs(id INTEGER PRIMARY KEY,user_id TEXT COLLATE NOCASE,role TEXT,content TEXT,created_at REAL,expires_at REAL,is_reflected INTEGER);
CREATE TABLE relationship_state(user_id TEXT PRIMARY KEY,stage TEXT,recent_mood TEXT,updated_at REAL);
CREATE TABLE tasks(id INTEGER PRIMARY KEY,user_id TEXT COLLATE NOCASE,title TEXT,status TEXT,summary TEXT,created_at REAL,updated_at REAL);
CREATE TABLE auto_facts(id INTEGER PRIMARY KEY,user_id TEXT COLLATE NOCASE,kind TEXT,value TEXT,surface TEXT,session TEXT,role TEXT,event_id INTEGER,hits INTEGER,first_seen REAL,last_seen REAL,UNIQUE(kind,value));
CREATE TABLE embeddings(record_id INTEGER,record_type TEXT,updated_at REAL);
CREATE TABLE reflection_batches(batch_id TEXT PRIMARY KEY,user_id TEXT COLLATE NOCASE,raw_ids TEXT,content_hash TEXT,state TEXT,error TEXT,created_at REAL,updated_at REAL);
CREATE TABLE reflection_work(owner TEXT COLLATE NOCASE,state TEXT);
CREATE TABLE reflection_control(owner TEXT COLLATE NOCASE,mode TEXT);
CREATE TABLE reflection_raw_event_links(raw_id INTEGER PRIMARY KEY,event_id INTEGER UNIQUE,owner TEXT COLLATE NOCASE,raw_sha256 TEXT,event_sha256 TEXT);
CREATE TABLE archive_batches(archive_id TEXT PRIMARY KEY,user_id TEXT COLLATE NOCASE,source_kind TEXT,source_ids TEXT,payload_sha256 TEXT,zip_path TEXT,state TEXT,created_at REAL,committed_at REAL);
"""

def fixture(path):
    with sqlite3.connect(path) as c:
        c.executescript(SCHEMA)
        for ix in range(1, 9):
            role = "assistant" if ix % 2 == 0 else "user"
            value = f"{OWN_MARKER} alpha {ix}" + (f" valid-owner-value {UNSAFE}" if ix == 1 else "")
            c.execute("INSERT INTO event_stream VALUES (?,?,?,?,?,?,?,?,?,?)",
                      (ix, "session-alpha", OWNER, "chat", role, value, None, None, "live" if ix < 5 else "import", START+86400*(ix//3)))
        c.execute("INSERT INTO event_stream VALUES (?,?,?,?,?,?,?,?,?,?)",
                  (99,"foreign-session",FOREIGN,"chat","user",FOREIGN_MARKER+" alpha",None,None,"live",START))
        c.execute("INSERT INTO event_stream VALUES (?,?,?,?,?,?,?,?,?,?)",
                  (100,"null-session",None,"chat","user","missing-owner-secret",None,None,"live",START))
        for u, marker, ident in [(OWNER,OWN_MARKER,1),(FOREIGN,FOREIGN_MARKER,2)]:
            c.execute("INSERT INTO l0_profile VALUES (?,?,?,?,?,?,?,?)",(ident,u,"stable","name",marker,.8,START,START))
            c.execute("INSERT INTO l1_working VALUES (?,?,?,?,?)",(ident,u,"current",marker,START))
            c.execute("INSERT INTO l2_events VALUES (?,?,?,?,?,?,?,?,?,?)",(ident,u,START,marker,"[]",None,"[]",.5,START,""))
            c.execute("INSERT INTO raw_logs VALUES (?,?,?,?,?,?,?)",(ident,u,"user",marker,START,None,1))
            c.execute("INSERT INTO relationship_state VALUES (?,?,?,?)",(u,marker,"calm",START))
            c.execute("INSERT INTO tasks VALUES (?,?,?,?,?,?,?)",(ident,u,"task", "active", marker,START,START))
            c.execute("INSERT INTO reflection_batches VALUES (?,?,?,?,?,?,?,?)",(f"batch-{ident}",u,str(ident),"hash","committed",None,START,START))
            c.execute("INSERT INTO reflection_control VALUES (?,?)",(u,"off"))
            c.execute("INSERT INTO archive_batches VALUES (?,?,?,?,?,?,?,?,?)",(f"archive-{ident}",u,"raw_logs",str(ident),"hash",f"/never/open/{marker}.zip","committed",START,START))
        # A valid reference, two maliciously inconsistent rows, and an owner row
        # without evidence: globally unique facts can be contaminated by updates.
        for args in [(1,OWNER,"valid-owner-value",OWN_MARKER,1),
                     (2,OWNER,"foreign-owner-link",FOREIGN_MARKER,99),
                     (3,FOREIGN,"foreign-fact-to-owner",FOREIGN_MARKER,1),
                     (4,OWNER,"missing-event-link",FOREIGN_MARKER,404),
                     (5,OWNER,"null-event-link",FOREIGN_MARKER,None)]:
            ident,u,value,surface,eid=args
            c.execute("INSERT INTO auto_facts VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                      (ident,u,"url",value,surface,"session-foreign","user",eid,3,START,START))
        c.execute("UPDATE raw_logs SET content=(SELECT content FROM event_stream WHERE id=1) WHERE id=1")
        c.row_factory=sqlite3.Row
        raw=c.execute("SELECT * FROM raw_logs WHERE id=1").fetchone()
        event=c.execute("SELECT * FROM event_stream WHERE id=1").fetchone()
        def digest(row,fields):
            return hashlib.sha256(json.dumps({k:row[k] for k in fields},ensure_ascii=True,sort_keys=True,separators=(",",":")).encode("ascii")).hexdigest()
        a=digest(raw,("id","user_id","role","content","created_at","expires_at"))
        b=digest(event,("id","session","user_id","kind","role","content","sha256","ref","source","created_at"))
        c.execute("INSERT INTO reflection_raw_event_links VALUES (?,?,?,?,?)",(1,1,OWNER,a,b))
        c.execute("INSERT INTO reflection_raw_event_links VALUES (?,?,?,?,?)",(2,2,FOREIGN,"bad-digest","bad-digest"))
        batchhash=hashlib.sha256(json.dumps([[raw["id"],raw["role"],raw["content"]]],ensure_ascii=False,sort_keys=True).encode()).hexdigest()
        archivehash=hashlib.sha256(json.dumps([dict(raw)],ensure_ascii=False,sort_keys=True,default=str).encode()).hexdigest()
        c.execute("UPDATE reflection_batches SET content_hash=? WHERE batch_id='batch-1'",(batchhash,))
        c.execute("UPDATE archive_batches SET payload_sha256=? WHERE archive_id='archive-1'",(archivehash,))

class IndependentHTTP(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        root=Path(self.tmp.name)
        self.data=root/"data"
        self.data.mkdir()
        self.db=self.data/"cyrene_memory.db"
        fixture(self.db)
        self.config=root/"host.json"
        self.config.write_text(json.dumps({"owner_user_id":OWNER,"subject_id":"local"}))
        self.token_file=root/"token"
        self.token_file.write_text(TOKEN+"\n")
        self.revoke=root/"revoke"
        self.server=None

    def tearDown(self):
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
            self.thread.join(timeout=3)
        self.tmp.cleanup()

    def start(self, enabled=True, secure=True):
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
        kwargs=dict(host="127.0.0.1",port=0,
                    static_dir=Path(__file__).resolve().parents[1]/"frontend",
                    aggregator=MatrixAggregator(self.data,self.config),
                    token=TOKEN,token_file=self.token_file,revoke_file=self.revoke,
                    secure_cookie=secure)
        # Baseline accepts no new keyword; use old server default to capture
        # semantic absence instead of reporting only interface TypeErrors.
        if enabled:
            kwargs["memory_body_enabled"]=True
        try:
            self.server=make_server(**kwargs)
        except TypeError as e:
            if "memory_body_enabled" not in str(e):
                raise
            kwargs.pop("memory_body_enabled")
            self.server=make_server(**kwargs)
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True)
        self.thread.start()
        self.port=self.server.server_address[1]

    def request(self, method,path,body=None,token=TOKEN,headers=None):
        h={"Host":f"127.0.0.1:{self.port}"}
        if token is not None:
            h["Authorization"]="Bearer "+token
        if body is not None:
            h["Content-Type"]="application/json"
            body=json.dumps(body).encode()
        h.update(headers or {})
        c=http.client.HTTPConnection("127.0.0.1",self.port,timeout=6)
        try:
            c.request(method,path,body,headers=h)
            r=c.getresponse()
            return r.status,{k.lower():v for k,v in r.getheaders()},r.read().decode()
        finally:
            c.close()

    def search(self, **kwargs):
        status, headers, raw=self.request("POST",BASE+"/search",kwargs)
        self.assertEqual(status,200,raw)
        self.assertEqual(headers["cache-control"],"no-store")
        for forbidden in (FOREIGN_MARKER,"foreign-session","session-foreign","missing-owner-secret","/never/open/"):
            self.assertNotIn(forbidden,raw)
        return json.loads(raw)

    def detail(self, kind, ident):
        status,headers,raw=self.request("POST",BASE+"/detail",{"kind":kind,"id":str(ident)})
        self.assertEqual(status,200,raw)
        self.assertEqual(headers["cache-control"],"no-store")
        self.assertNotIn(FOREIGN_MARKER,raw)
        return json.loads(raw)["item"]

    def login(self):
        conn=http.client.HTTPConnection("127.0.0.1",self.port,timeout=6)
        conn.request("POST","/matrix/auth/login",urllib.parse.urlencode({"token":TOKEN}),
                     {"Host":f"127.0.0.1:{self.port}","Content-Type":"application/x-www-form-urlencoded"})
        result=conn.getresponse()
        self.assertEqual(result.status,303)
        cookie=result.getheader("Set-Cookie")
        result.read()
        conn.close()
        self.assertIn("HttpOnly",cookie)
        self.assertIn("Secure",cookie)
        return cookie.split(";",1)[0]

    def test_default_off(self):
        self.start(enabled=False,secure=False)
        status,_,raw=self.request("GET",BASE+"/capabilities")
        self.assertEqual(status,200)
        self.assertFalse(json.loads(raw)["enabled"])
        for route,payload in [("search",{}),("detail",{"kind":"event_stream","id":"1"})]:
            status,_,raw=self.request("POST",BASE+"/"+route,payload)
            self.assertEqual(status,403,raw)
            self.assertNotIn(OWN_MARKER,raw)
        self.assertEqual(self.request("GET","/matrix/api/memory")[0],200)

    def test_auth_and_override(self):
        self.start()
        for tok in (None,"wrong-token"):
            self.assertEqual(self.request("POST",BASE+"/search",{},token=tok)[0],401)
        for selector in ("owner","user_id","subject_id","db_path","sql"):
            status,_,raw=self.request("POST",BASE+"/search",{selector:FOREIGN})
            self.assertEqual(status,400,raw)
        for bad in ("99","100"):
            status,_,raw=self.request("POST",BASE+"/detail",{"kind":"event_stream","id":bad})
            self.assertEqual(status,404,raw)
        self.assertEqual(self.request("POST",BASE+"/search",{},headers={"Origin":"https://evil.invalid","Sec-Fetch-Site":"cross-site"})[0],403)
        self.assertEqual(self.request("POST",BASE+"/search",{},headers={"Host":"evil.invalid"})[0],403)

    def test_exact_owner_and_role_source(self):
        self.start()
        result=self.search(kind="event_stream",limit=20)
        self.assertEqual(result["total"],8)
        items=result["items"]
        self.assertEqual({str(x["id"]) for x in items},set(map(str,range(1,9))))
        self.assertEqual({x["role"] for x in items},{"user","assistant"})
        self.assertEqual({x["source"] for x in items},{"live","import"})
        self.assertIn(UNSAFE,self.detail("event_stream",1)["content"])

    def test_paginated_filter_literal(self):
        self.start()
        entire=self.search(kind="event_stream",q="alpha",limit=20)
        self.assertEqual(entire["total"],8)
        chunks=[]
        for p in (1,2,3):
            part=self.search(kind="event_stream",q="alpha",page=p,limit=3)
            self.assertEqual(part["total"],8)
            chunks.extend(str(i["id"]) for i in part["items"])
        self.assertEqual(chunks,[str(i["id"]) for i in entire["items"]])
        self.assertEqual(len(set(chunks)),8)
        self.assertEqual(self.search(kind="event_stream",source="import")["total"],4)
        self.assertEqual(self.search(kind="event_stream",q="%")["total"],0)
        self.assertEqual(self.search(kind="event_stream",q="' OR 1=1 --")["total"],0)
        self.assertEqual(self.search(kind="event_stream",start="2026-01-02",end="2026-01-03")["total"],6)

    def test_categories_and_provenance(self):
        self.start()
        r=self.search(limit=20)
        cats={x["category"]:x for x in r["categories"]}
        for kind in ("event_stream","l0","l1","l2","auto_facts","relationship","tasks","reflection","archives"):
            with self.subTest(kind=kind):
                self.assertIn(kind,cats)
                self.assertTrue(cats[kind]["available"])
                self.assertGreater(self.search(kind=kind)["total"],0)
        valid=self.detail("auto_facts",1)
        self.assertTrue(any(x["category"]=="event_stream" and str(x["id"])=="1" for x in valid["relations"]),valid)
        for ident in (2,3,4,5):
            status,_,raw=self.request("POST",BASE+"/detail",{"kind":"auto_facts","id":str(ident)})
            self.assertEqual(status,404,raw)
        self.assertFalse(self.detail("l0",1)["relations"],"same numeric id is not provenance")
        self.assertNotIn("/never/open/",json.dumps(self.detail("archives","archive-1")))

    def test_verified_relation_and_drift(self):
        self.start()
        self.assertTrue(any(x["category"]=="raw_logs" and str(x["id"])=="1" for x in self.detail("event_stream",1)["relations"]))
        self.assertTrue(any(x["category"]=="event_stream" and str(x["id"])=="1" for x in self.detail("raw_logs",1)["relations"]))
        for kind,ident in (("reflection","batch-1"),("archives","archive-1")):
            self.assertTrue(any(x["category"]=="raw_logs" and str(x["id"])=="1" for x in self.detail(kind,ident)["relations"]))
        # Independent same-owner mutation invalidates all verified historical hashes.
        with sqlite3.connect(self.db) as conn:
            conn.execute("UPDATE raw_logs SET content='drifted raw' WHERE id=1")
        for kind,ident in (("event_stream",1),("raw_logs",1),("reflection","batch-1"),("archives","archive-1")):
            self.assertFalse(self.detail(kind,ident)["relations"])

    def test_no_mutation_and_logs(self):
        self.start()
        before=hashlib.sha256(self.db.read_bytes()).hexdigest()
        log=io.StringIO()
        with contextlib.redirect_stderr(log):
            self.search(q=OWN_MARKER)
            self.detail("event_stream",1)
            for method in ("PUT","PATCH","DELETE"):
                self.assertEqual(self.request(method,BASE+"/detail",{"kind":"event_stream","id":"1"})[0],405)
            self.assertNotEqual(self.request("GET",BASE+"/search?q="+OWN_MARKER)[0],200)
            self.assertNotEqual(self.request("GET",BASE+"/export")[0],200)
        self.assertEqual(before,hashlib.sha256(self.db.read_bytes()).hexdigest())
        self.assertNotIn(OWN_MARKER,log.getvalue())
        self.assertNotIn(UNSAFE,log.getvalue())
        self.assertNotIn(TOKEN,log.getvalue())

    def test_revocation_and_cookie(self):
        self.start()
        cookie=self.login()
        hs={"Cookie":cookie}
        self.assertEqual(self.request("POST",BASE+"/search",{},token=None,headers=hs)[0],200)
        self.revoke.touch()
        self.assertEqual(self.request("POST",BASE+"/search",{},token=None,headers=hs)[0],403)
        self.assertEqual(self.request("POST",BASE+"/search",{})[0],403)
        self.revoke.unlink()
        self.assertEqual(self.request("POST",BASE+"/search",{},token=None,headers=hs)[0],401)
        self.assertEqual(self.request("POST",BASE+"/search",{})[0],200)
        newcookie=self.login()
        self.token_file.write_text("rotated-synthetic-token-1234")
        self.assertEqual(self.request("POST",BASE+"/search",{},token=None,headers={"Cookie":newcookie})[0],401)
        self.assertEqual(self.request("POST",BASE+"/search",{})[0],401)

    def test_subject_authority_change_cannot_reopen_old_sessions(self):
        self.start()
        oldcookie=self.login()
        self.assertEqual(self.request("POST",BASE+"/search",{},token=None,headers={"Cookie":oldcookie})[0],200)
        self.config.write_text(json.dumps({"owner_user_id":FOREIGN,"subject_id":"local"}))
        status,_,raw=self.request("POST",BASE+"/search",{})
        self.assertEqual(status,403,raw)
        self.assertNotIn(OWN_MARKER,raw)
        self.config.write_text(json.dumps({"owner_user_id":OWNER,"subject_id":"local"}))
        status,_,raw=self.request("POST",BASE+"/search",{},token=None,headers={"Cookie":oldcookie})
        self.assertIn(status,(401,403),raw)
        self.assertNotIn(OWN_MARKER,raw)
        status,_,raw=self.request("POST",BASE+"/search",{})
        self.assertIn(status,(401,403),raw)
        self.assertNotIn(OWN_MARKER,raw)

    def test_inflight_revocation_rechecks_before_delivery(self):
        self.start()
        center=getattr(self.server,"memory_center",None)
        self.assertIsNotNone(center,"no memory center adapter")
        original=center.records
        entered=threading.Event()
        resume=threading.Event()
        result=[]
        errors=[]
        def delayed(**kwargs):
            value=original(**kwargs)
            entered.set()
            if not resume.wait(5):
                raise RuntimeError("test barrier timeout")
            return value
        def read():
            try:
                result.append(self.request("POST",BASE+"/search",{}))
            except Exception as exc:
                errors.append(exc)
        center.records=delayed
        thread=threading.Thread(target=read,daemon=True)
        thread.start()
        try:
            self.assertTrue(entered.wait(5),"HTTP handler never received records")
            self.revoke.touch()
            self.assertEqual(self.request("GET",BASE+"/capabilities")[0],403)
        finally:
            resume.set()
            thread.join(6)
            center.records=original
        self.assertFalse(errors)
        self.assertEqual(len(result),1)
        self.assertEqual(result[0][0],403)
        self.assertNotIn(OWN_MARKER,result[0][2])

    def test_missing_category_is_not_empty_or_global(self):
        with sqlite3.connect(self.db) as conn:
            conn.execute("DROP TABLE l2_events")
        self.start()
        r=self.search(kind="event_stream")
        cats={item["category"]:item for item in r["categories"]}
        self.assertFalse(cats["l2"]["available"])
        self.assertIsNone(cats["l2"]["count"])
        self.assertEqual(r["total"],8)

    def test_invalid_pagination_and_date(self):
        self.start()
        for query in ({"page":0},{"limit":-1},{"limit":10000},{"page":True},
                      {"start":"not-a-date"},{"start":"2026-01-03","end":"2026-01-01"},
                      {"kind":"unknown"}, {"q": ["abc"]}):
            with self.subTest(query=query):
                status,_,raw=self.request("POST",BASE+"/search",query)
                self.assertEqual(status,400,raw)

    def test_requires_secure_cookie(self):
        with self.assertRaises(ValueError):
            self.start(enabled=True,secure=False)

    def test_missing_authority(self):
        self.config.write_text("{}")
        with self.assertRaises(ValueError):
            MatrixAggregator(self.data,self.config)

    def test_wal_snapshot(self):
        # Keep the real writer connected with a committed WAL frame.
        writer=sqlite3.connect(self.db)
        try:
            self.assertEqual(writer.execute("PRAGMA journal_mode=WAL").fetchone()[0],"wal")
            writer.execute("PRAGMA wal_autocheckpoint=0")
            writer.execute("UPDATE event_stream SET content=? WHERE id=1",("wal-recent-committed",))
            writer.commit()
            wal=Path(str(self.db)+"-wal")
            before=(self.db.read_bytes(),wal.read_bytes())
            self.start()
            self.assertIn("wal-recent-committed",self.detail("event_stream",1)["content"])
            self.assertEqual(before,(self.db.read_bytes(),wal.read_bytes()))
            # A reader must not release or interfere with the actual writer lock.
            writer.execute("BEGIN IMMEDIATE")
            competitor = """import sqlite3,sys
c=sqlite3.connect(sys.argv[1],timeout=0)
try:
 c.execute('BEGIN IMMEDIATE')
except sqlite3.OperationalError as exc:
 print('busy' if 'locked' in str(exc) else 'other_error')
else:
 print('acquired')
 c.rollback()
finally:
 c.close()
"""
            def probe():
                return subprocess.check_output([sys.executable,"-c",competitor,str(self.db)],text=True).strip()
            self.assertEqual(probe(),"busy")
            self.search(kind="event_stream")
            self.assertEqual(probe(),"busy")
            writer.rollback()
            self.assertEqual(probe(),"acquired")
        finally:
            writer.close()

if __name__=="__main__":
    unittest.main()
