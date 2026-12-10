# A 组复核：Copilot B4 六条候选问题

复核对象：运行目录 df39d6e（v2.1.2）。逐条对照真实代码，标明成立与否及证据。

## 1 · 共享 `_current_query` 并发污染 —— 不成立
· `grep -n "self\._query\|_current" main.py` 无命中
· query 全程作为函数参数传递：`_query_vector(query)` main.py:200/303/547、`_build_memory_block(user_id, query)`
· 结论：该问题属于旧快照（v2.1.0），当前代码不存在此字段

## 2 · 向量召回缺用户隔离 —— 不成立
· main.py:1014-1016 `FROM embeddings e JOIN l2_events l ON l.id=e.record_id WHERE e.record_type='l2' AND l.user_id=?`
· main.py:1050-1052 同样 JOIN l1_working 且 `l.user_id=?`
· recall.py:236-238 `JOIN event_stream s ... AND s.user_id=?`
· 二次过滤也带 user_id：main.py:226、326
· 结论：三处 embedding 查询全部带用户过滤，输出层无跨用户风险

## 3 · 归档删除非原子 —— 成立（真问题）
· storage.py:396-410：写 temp jsonl → 打包 zip → 删 temp → `DELETE FROM raw_logs` → commit
· main.py:1329-1370：另一份 L1 归档实现，同样先 zip 后删
· 风险：zip 写入成功但 DELETE 失败 → 重跑生成同名/新增 zip，archive 目录堆积重复内容
· 建议：先落 archive 候选快照 + 唯一 archive_id，再单事务删除；重跑按 id 范围幂等跳过已归档区间

## 4 · 页面 L0 移动跨存储提交 —— 不成立
· page_api.py:273 调用 `storage.move_l0_atomic(rid, target, owner)`
· storage.py:685 `def move_l0_atomic(...)` 单连接单事务完成
· 结论：已事务化，这条是旧快照遗留判断

## 5 · 反思任务无登记/去重 —— 部分成立
· 已修部分：main.py:740 走 `self._track(asyncio.create_task(...))`，`_track` 维护 `_bg_tasks` 集合，terminate 时可统一取消
· 未修部分：仍无 per-user 并发上限与批次去重，同一用户连续触发可同时跑多个反思，重复读取同批 raw_logs
· 建议：按 user_id 单飞（已有运行中则跳过或排队），并记录 batch_id

## 6 · 反思标记与写入不在同一事务 —— 成立（真问题）
· storage.py:533-541 `mark_l1_reflected(ids)` 独立连接独立 commit
· main.py 反思流程：先解析写入，再标记；任一步失败即出现「原料未标 → 重复提取」或「已标 → 本轮丢失」
· 建议：引入 reflection_batch 表，批次状态机（pending/writing/done），标记与写入同事务或可重放

## 汇总
· 无效（旧快照判断）：1、2、4
· 真问题待修：3（归档幂等）、6（反思事务边界）
· 部分有效：5（去重缺失，取消已具备）
