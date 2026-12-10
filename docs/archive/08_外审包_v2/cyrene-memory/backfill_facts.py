"""第三层 · 历史回填：把已有 event_stream 的对话重新抽一遍进 auto_facts。
幂等：同 (kind, value) 只累加 hits，重复跑安全。"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from extractor import extract
import sqlite3, time

DB = os.environ.get("CYRENE_DB", "/root/astrbot-data/data/plugin_data/astrbot_plugin_cyrene_memory/cyrene_memory.db")
conn = sqlite3.connect(DB)
rows = conn.execute("SELECT id, session, user_id, role, content FROM event_stream WHERE kind='chat'").fetchall()
now = time.time()
n_msg = n_fact = 0
for rid, session, uid, role, content in rows:
    fs = extract(content or "")
    if not fs:
        continue
    n_msg += 1
    for kind, value, surface in fs:
        conn.execute(
            "INSERT INTO auto_facts (kind, value, surface, session, user_id, role, event_id, hits, first_seen, last_seen)"
            " VALUES (?,?,?,?,?,?,?,1,?,?)"
            " ON CONFLICT(kind, value) DO UPDATE SET hits = hits + 1, last_seen = excluded.last_seen",
            (kind, value, surface, session or "", uid or "", role, rid, now, now),
        )
        n_fact += 1
conn.commit()
print(f"回填完成：扫描 {len(rows)} 条事件，{n_msg} 条有命中，写入事实 {n_fact} 次")
for k, c in conn.execute("SELECT kind, COUNT(*) FROM auto_facts GROUP BY kind ORDER BY 2 DESC"):
    print(f"  {k}: {c}")
