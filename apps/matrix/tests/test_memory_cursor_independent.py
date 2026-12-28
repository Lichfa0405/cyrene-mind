"""Independent keyset pagination acceptance frozen on public PR #30 a4c412b.

No real database, external services, or provider calls. Tests traverse actual
loopback HTTP and compare against independently sorted synthetic fixture rows.
"""
import hashlib
import json
import sqlite3
import time
import unittest
from unittest.mock import patch

import test_memory_center_independent as base

TOKEN, OWNER, FOREIGN, BASE = base.TOKEN, base.OWNER, base.FOREIGN, base.BASE
START = base.START

class CursorHTTP(unittest.TestCase):
    setUp = base.IndependentHTTP.setUp
    tearDown = base.IndependentHTTP.tearDown
    start = base.IndependentHTTP.start
    request = base.IndependentHTTP.request
    login = base.IndependentHTTP.login

    def page(self, *, cursor=None, token=TOKEN, headers=None, **filters):
        payload = {"pagination": "cursor", "cursor": cursor, **filters}
        status, h, raw = self.request("POST", BASE+"/search", payload, token=token, headers=headers)
        self.assertEqual(status, 200, raw)
        self.assertEqual(h["cache-control"], "no-store")
        self.assertNotIn(base.FOREIGN_MARKER, raw)
        data = json.loads(raw)
        self.assertIsInstance(data["has_more"], bool)
        self.assertEqual(bool(data["next_cursor"]), data["has_more"])
        self.assertLessEqual(len(data["items"]), payload.get("limit",20))
        return data

    def invalid(self, cursor, *, token=TOKEN, headers=None, **filters):
        status, _, raw = self.request("POST", BASE+"/search",
            {"pagination":"cursor","cursor":cursor,**filters}, token=token, headers=headers)
        self.assertEqual(status,400,raw)
        self.assertEqual(json.loads(raw)["error"],"invalid_cursor")
        self.assertNotIn(base.OWN_MARKER,raw)

    @staticmethod
    def ids(result):
        return [(str(x["category"]),str(x["id"])) for x in result["items"]]

    def seed_events(self,n):
        with sqlite3.connect(self.db) as c:
            c.execute("DELETE FROM event_stream")
            rows=[]
            for i in range(1,n+1):
                stamp=None if i%17==0 else START + (i%13)*86400
                rows.append((i,"session",OWNER,"chat","user",f"fixture-row {i}",None,None,"live",stamp))
            c.executemany("INSERT INTO event_stream VALUES (?,?,?,?,?,?,?,?,?,?)",rows)
            c.execute("INSERT INTO event_stream VALUES (?,?,?,?,?,?,?,?,?,?)",
                     (n+1,"foreign-session",FOREIGN,"chat","user",base.FOREIGN_MARKER,None,None,"live",START+999*86400))
        # Frozen oracle independent of paging SQL: nulls last, timestamp DESC,
        # id text BINARY DESC (public Matrix prior offset order).
        return [str(r[0]) for r in sorted(rows,key=lambda r: (r[-1] is not None,r[-1] or 0,str(r[0])),reverse=True)]

    def test_complete_tied_null_traversal_with_insert(self):
        expected=self.seed_events(277)
        self.start()
        filters={"kind":"event_stream","limit":17}
        first=self.page(**filters)
        self.assertEqual(first["total"],len(expected))
        seen=[x[1] for x in self.ids(first)]
        cursor=first["next_cursor"]
        self.assertIsInstance(cursor,str)
        with sqlite3.connect(self.db) as conn:
            # Newer row belongs before first page, therefore must not displace
            # previously unseen rows in this ongoing traversal.
            conn.execute("INSERT INTO event_stream VALUES (?,?,?,?,?,?,?,?,?,?)",
                         (1000,"session",OWNER,"chat","user","new head",None,None,"live",START+500*86400))
        for _ in range(30):
            if cursor is None:
                break
            result=self.page(cursor=cursor,**filters)
            self.assertIsNone(result["total"],"exact count must not repeat on continuation")
            self.assertTrue(all(c["count"] is None for c in result.get("categories",[])))
            self.assertEqual(result.get("sources",[]),[])
            seen.extend(x[1] for x in self.ids(result))
            cursor=result["next_cursor"]
        self.assertIsNone(cursor)
        self.assertEqual(seen,expected)
        self.assertEqual(len(seen),len(set(seen)))
        self.assertEqual(self.ids(self.page(**filters))[0],("event_stream","1000"))

    def test_cross_category_equal_timestamp(self):
        self.start()
        legacy=self.request("POST",BASE+"/search",{"kind":"all","limit":100})
        self.assertEqual(legacy[0],200)
        expected=self.ids(json.loads(legacy[2]))
        seen=[]
        cursor=None
        for _ in range(30):
            result=self.page(cursor=cursor,kind="all",limit=2)
            seen.extend(self.ids(result))
            cursor=result["next_cursor"]
            if cursor is None:
                break
        self.assertIsNone(cursor)
        self.assertEqual(seen,expected)
        self.assertEqual(len(seen),len(set(seen)))

    def test_tamper_filter_limit_and_owner_override(self):
        self.start()
        cursor=self.page(kind="event_stream",limit=2,q="alpha")["next_cursor"]
        self.assertIsInstance(cursor,str)
        changed=("A" if cursor[0]!="A" else "B")+cursor[1:]
        for bad in (changed, cursor+"junk","' OR 1=1 --","x"*8192):
            if len(bad)>8191:
                status,_,_=self.request("POST",BASE+"/search",{"pagination":"cursor","cursor":bad,"kind":"event_stream","limit":2,"q":"alpha"})
                self.assertEqual(status,400)
            else:
                self.invalid(bad,kind="event_stream",limit=2,q="alpha")
        for changes in ({"kind":"raw_logs"},{"limit":3},{"q":"other"},{"source":"live"},{"start":"2026-01-01"},{"end":"2026-01-03"}):
            filters={"kind":"event_stream","limit":2,"q":"alpha",**changes}
            self.invalid(cursor,**filters)
        status,_,raw=self.request("POST",BASE+"/search",
            {"pagination":"cursor","kind":"event_stream","limit":2,"q":"alpha","cursor":cursor,"subject_id":FOREIGN})
        self.assertEqual(status,400,raw)
        self.assertNotIn(base.FOREIGN_MARKER,raw)
        self.assertTrue(self.page(cursor=cursor,kind="event_stream",limit=2,q="alpha")["items"])

    def test_cookie_binding_logout_and_regrant(self):
        self.start()
        first=self.login()
        second=self.login()
        filters={"kind":"event_stream","limit":2}
        cursor=self.page(token=None,headers={"Cookie":first},**filters)["next_cursor"]
        self.invalid(cursor,token=None,headers={"Cookie":second},**filters)
        self.invalid(cursor,**filters)
        self.assertTrue(self.page(cursor=cursor,token=None,headers={"Cookie":first},**filters)["items"])
        self.assertEqual(self.request("POST","/matrix/auth/logout",token=None,headers={"Cookie":first})[0],303)
        self.assertEqual(self.request("POST",BASE+"/search",{"pagination":"cursor","cursor":cursor,**filters},
            token=None,headers={"Cookie":first})[0],401)
        renewed=self.login()
        self.invalid(cursor,token=None,headers={"Cookie":renewed},**filters)

    def test_bearer_rotation_revoke_restart(self):
        self.start()
        f={"kind":"event_stream","limit":2}
        cursor=self.page(**f)["next_cursor"]
        rotated="new-synthetic-rotated-token-123456"
        self.token_file.write_text(rotated+"\n")
        self.assertEqual(self.request("POST",BASE+"/search",{"pagination":"cursor","cursor":cursor,**f})[0],401)
        self.invalid(cursor,token=rotated,**f)
        fresh=self.page(token=rotated,**f)["next_cursor"]
        self.revoke.touch()
        self.assertEqual(self.request("POST",BASE+"/search",{"pagination":"cursor","cursor":fresh,**f},token=rotated)[0],403)
        self.revoke.unlink()
        self.invalid(fresh,token=rotated,**f)
        current=self.page(token=rotated,**f)["next_cursor"]
        self.start()
        self.invalid(current,token=rotated,**f)

    def test_expiry_and_bounded_registry(self):
        self.start()
        self.assertTrue(hasattr(self.server,"cursor_clock"))
        self.assertEqual(self.server.cursor_ttl,900)
        self.assertEqual(self.server.cursor_capacity,1024)
        now=[1000.0]
        self.server.cursor_clock=lambda:now[0]
        f={"kind":"event_stream","limit":2}
        cursor=self.page(**f)["next_cursor"]
        now[0]+=899
        self.assertTrue(self.page(cursor=cursor,**f)["items"])
        now[0]+=2
        self.invalid(cursor,**f)
        # Use a small registry only in this test. Oldest idle token is evicted;
        # prove no stale continuation persists when capacity is exceeded.
        self.server.cursor_capacity=2
        cursors=[self.page(**f)["next_cursor"] for _ in range(3)]
        self.assertEqual(len(set(cursors)),3)
        self.invalid(cursors[0],**f)
        self.assertTrue(self.page(cursor=cursors[-1],**f)["items"])

    def test_owner_change_rejects_old_cursor(self):
        self.start()
        f={"kind":"event_stream","limit":2}
        cursor=self.page(**f)["next_cursor"]
        self.config.write_text(json.dumps({"owner_user_id":FOREIGN,"subject_id":"local"}))
        status,_,raw=self.request("POST",BASE+"/search",{"pagination":"cursor","cursor":cursor,**f})
        self.assertEqual(status,403,raw)
        self.assertNotIn(base.OWN_MARKER,raw)
        self.start()
        self.invalid(cursor,**f)

    def test_cursor_invalid_combinations_and_literal_search(self):
        self.start()
        self.assertEqual(self.page(kind="event_stream",q="%")["total"],0)
        self.assertEqual(self.page(kind="event_stream",q="' OR 1=1 --")["total"],0)
        for body in (
            {"pagination":"cursor","page":2},
            {"pagination":"wrong"},
            {"pagination":"cursor","limit":101},
            {"pagination":"cursor","cursor":12},
            {"pagination":"cursor","cursor":[]},
            {"pagination":"offset","cursor":"garbage"}
        ):
            with self.subTest(body=body):
                status,_,raw=self.request("POST",BASE+"/search",body)
                self.assertEqual(status,400,raw)

    def test_continuation_sql_work_and_readonly_pressure(self):
        # Real SQLite read statements from actual HTTP handler. No fixture-side
        # index is added, and bounded response is verified at 5K and 20K rows.
        for n in (5000,20000):
            with self.subTest(rows=n):
                self.seed_events(n)
                self.start()
                before=hashlib.sha256(self.db.read_bytes()).hexdigest()
                with sqlite3.connect(self.db) as c:
                    schema_before=c.execute("SELECT name,sql FROM sqlite_master WHERE type='index' ORDER BY name").fetchall()
                traces=[]
                original=sqlite3.connect
                def traced(*args, _original=original, _traces=traces, **kwargs):
                    conn=_original(*args,**kwargs)
                    conn.set_trace_callback(_traces.append)
                    return conn
                with patch("sqlite3.connect",side_effect=traced):
                    begin=time.monotonic()
                    first=self.page(kind="event_stream",limit=25)
                    first_elapsed=time.monotonic()-begin
                    self.assertEqual(first["total"],n)
                    traces.clear()
                    begin=time.monotonic()
                    second=self.page(cursor=first["next_cursor"],kind="event_stream",limit=25)
                    next_elapsed=time.monotonic()-begin
                self.assertIsNone(second["total"])
                self.assertEqual(len(second["items"]),25)
                relevant=[s.upper() for s in traces if "SELECT" in s.upper()]
                self.assertTrue(relevant,"trace must observe actual reader SQL")
                self.assertFalse(any(" OFFSET " in s for s in relevant),relevant)
                self.assertFalse(any("COUNT(" in s.replace(" ","") for s in relevant),relevant)
                self.assertEqual(before,hashlib.sha256(self.db.read_bytes()).hexdigest())
                with sqlite3.connect(self.db) as c:
                    self.assertEqual(schema_before,c.execute("SELECT name,sql FROM sqlite_master WHERE type='index' ORDER BY name").fetchall())
                print(f"cursor_pressure rows={n} first_s={first_elapsed:.6f} next_s={next_elapsed:.6f} statements={len(relevant)}")

    def test_legacy_offset_contract_stays_intact(self):
        self.start()
        status,_,raw=self.request("POST",BASE+"/search",{"kind":"event_stream","page":2,"limit":3})
        self.assertEqual(status,200,raw)
        body=json.loads(raw)
        self.assertEqual((body["total"],body["page"],body["limit"]),(8,2,3))
        self.assertEqual(len(body["items"]),3)
        self.assertNotIn("next_cursor",body)
        self.assertNotIn("has_more",body)

if __name__=="__main__":
    unittest.main()
