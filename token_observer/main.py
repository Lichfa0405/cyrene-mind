"""Token 观测 · 主插件

只做观测：不存消息正文、不改别人的请求、任何异常都吞掉并计数。
数据源全部来自框架现成字段：
  on_llm_request  → req.system_prompt / req.prompt / req.contexts / provider.get_model()
  on_llm_response → resp.usage(TokenUsage) / resp.tools_call_name / resp.raw_completion.usage
拿不到的一律写 NULL 并标 usage_state=unavailable，不估算。
"""
import asyncio
import csv
import hashlib
import os
import time
import uuid

from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.provider import LLMResponse, ProviderRequest
from astrbot.api.star import Context, Star, register

from .storage import TokenObserverStorage, prefix_hash, umo_hash

MEM_START = "【系统注入的记忆上下文】"
MEM_END = "不要在回复中提及"

CSV_HEADER = [
    ("时间", "ts_human"), ("轮次ID", "turn_id"), ("会话", "umo_hash"),
    ("平台", "platform"), ("会话类型", "session_type"), ("模型", "model"),
    ("System Prompt 字符", "sys_chars"), ("Prompt 总字符", "prompt_chars"),
    ("记忆注入字符", "mem_chars"), ("历史消息数", "ctx_count"),
    ("历史字符数", "ctx_chars"), ("输入 token(非缓存)", "in_other"),
    ("缓存命中 token", "in_cached"), ("输出 token", "out_tok"),
    ("最近请求上下文 token", "ctx_tokens"), ("usage 状态", "usage_state"),
    ("工具调用次数", "tool_calls"), ("工具名", "tools"), ("耗时秒", "latency"),
    ("Prompt 前缀指纹", "prompt_prefix"), ("System 前缀指纹", "sys_prefix"),
]


@register("astrbot_plugin_token_observer", "Lichfa0405",
          "模型 Token 消耗与上下文构成观测器（只统计，不存正文）", "v1.0.0", "")
class TokenObserver(Star):
    def __init__(self, context: Context, config: dict):
        super().__init__(context)
        self.config = config or {}
        self.enabled = self.config.get("enabled", True)
        self.keep_days = int(self.config.get("keep_days", 0) or 0)
        self.umo_tags = self._parse_tags(self.config.get("umo_tags", {}))
        self.export_dir = self.config.get("export_dir",
                                          "/root/astrbot-data/data/plugin_data/astrbot_plugin_token_observer/exports")
        self.storage = TokenObserverStorage()
        self._queue = None
        self._task = None
        self._pending = {}      # turn_id -> 请求侧记录（等 response 补齐）
        self._turns = {}        # turn_id -> 轮级累计
        self.err_count = 0
        self.drop_count = 0
        self.written = 0
        logger.info(f"[TokenObserver] 已加载 enabled={self.enabled} keep_days={self.keep_days}")

    # ---------- 内部工具 ----------
    @staticmethod
    def _parse_tags(raw):
        if isinstance(raw, dict):
            return raw
        if isinstance(raw, str) and raw.strip():
            try:
                import json
                v = json.loads(raw)
                return v if isinstance(v, dict) else {}
            except Exception:
                return {}
        return {}

    def _ensure_writer(self):
        if self._task is None or self._task.done():
            self._queue = asyncio.Queue(maxsize=2000)
            self._task = asyncio.get_running_loop().create_task(self._writer_loop())

    async def _writer_loop(self):
        interval = float(self.config.get("flush_interval", 2) or 2)
        last_purge = 0.0
        while True:
            try:
                await asyncio.sleep(interval)
                reqs, turns = [], []
                while True:
                    try:
                        kind, row = self._queue.get_nowait()
                    except asyncio.QueueEmpty:
                        break
                    (reqs if kind == "req" else turns).append(row)
                if reqs or turns:
                    await asyncio.to_thread(self.storage.insert_requests, reqs)
                    await asyncio.to_thread(self.storage.upsert_turns, turns)
                    self.written += len(reqs)
                if self.keep_days > 0 and time.time() - last_purge > 3600:
                    cutoff = time.time() - self.keep_days * 86400
                    await asyncio.to_thread(self.storage.purge_before, cutoff)
                    last_purge = time.time()
            except asyncio.CancelledError:
                return
            except Exception as e:      # 写盘失败也不能停
                self.err_count += 1
                logger.warning(f"[TokenObserver] 写盘失败: {e}")

    def _psuh(self, kind, row):
        try:
            self._ensure_writer()
            self._queue.put_nowait((kind, row))
        except asyncio.QueueFull:
            self.drop_count += 1
        except Exception as e:
            self.err_count += 1
            logger.warning(f"[TokenObserver] 入队失败: {e}")

    def _scan_mem(self, prompt: str):
        """返回 (注入字符数 or None, 是否有注入)。认注入块首尾标记，不问记忆插件。"""
        if not prompt:
            return 0, False
        i = prompt.find(MEM_START)
        if i < 0:
            return 0, False
        j = prompt.find(MEM_END, i)
        if j >= 0:
            return j + len(MEM_END) - i, True
        return len(prompt) - i, True

    def _classify(self, umo: str, has_mem: bool, has_tool: bool) -> str:
        tag = self.umo_tags.get(umo) or self.umo_tags.get(umo_hash(umo))
        if tag:
            return f"项目·{tag}"
        if has_mem and has_tool:
            return "记忆+工具"
        if has_mem:
            return "记忆"
        if has_tool:
            return "工具"
        return "普通"

    def _turn_id(self, event: AstrMessageEvent) -> str:
        try:
            tid = event.get_extra("tokenobs_turn")
            if tid:
                return tid
            tid = uuid.uuid4().hex[:12]
            event.set_extra("tokenobs_turn", tid)
            return tid
        except Exception:
            return uuid.uuid4().hex[:12]

    def _model(self, event) -> str:
        try:
            provider = self.context.get_using_provider(umo=event.unified_msg_origin)
            if provider:
                return provider.get_model() or "unknown"
        except Exception:
            pass
        return "unknown"

    # ---------- 钩子：请求侧 ----------
    @filter.on_llm_request()
    async def on_req(self, event: AstrMessageEvent, req: ProviderRequest):
        if not self.enabled:
            return
        try:
            self._ensure_writer()
            now = time.time()
            turn_id = self._turn_id(event)
            umo = event.unified_msg_origin or ""
            prompt = req.prompt or ""
            sys_p = req.system_prompt or ""
            ctx = req.contexts or []
            ctx_chars = 0
            for m in ctx:
                c = m.get("content") if isinstance(m, dict) else None
                if isinstance(c, list):
                    c = " ".join(str(x.get("text", "")) if isinstance(x, dict) else str(x) for x in c)
                ctx_chars += len(str(c or ""))

            mem_chars, has_mem = self._scan_mem(prompt)
            rec = {
                "ts": now,
                "turn_id": turn_id,
                "umo_hash": umo_hash(umo),
                "platform": (event.get_platform_name() or "")[:24],
                "model": self._model(event),
                "sys_chars": len(sys_p),
                "prompt_chars": len(prompt),
                "mem_chars": mem_chars,
                "ctx_count": len(ctx),
                "ctx_chars": ctx_chars,
                "in_other": None,
                "in_cached": None,
                "out_tok": None,
                "ctx_tokens": None,
                "usage_state": "pending",
                "tool_calls": 0,
                "tools": "",
                "latency": None,
                "prompt_prefix": prefix_hash(prompt),
                "sys_prefix": prefix_hash(sys_p),
                "session_type": "",
            }
            self._pending[turn_id + "|" + str(id(req))] = rec
            # 轮级累计
            t = self._turns.get(turn_id)
            if t is None:
                t = {"turn_id": turn_id, "start_ts": now, "end_ts": now, "umo_hash": rec["umo_hash"],
                     "platform": rec["platform"], "session_type": "", "model": rec["model"],
                     "req_count": 0, "in_other": 0, "in_cached": 0, "out_tok": 0,
                     "max_ctx_tokens": 0, "tool_calls": 0, "mem_chars": 0,
                     "has_mem": 0, "has_tool": 0, "usage_state": "ok",
                     "has_cached": False}
                self._turns[turn_id] = t
            t["req_count"] += 1
            t["end_ts"] = now
            if has_mem:
                t["has_mem"] = 1
                t["mem_chars"] += mem_chars or 0
            if len(self._turns) > 500:
                for k in list(self._turns)[:200]:
                    self._turns.pop(k, None)
            if len(self._pending) > 800:
                for k in list(self._pending)[:400]:
                    self._pending.pop(k, None)
        except Exception as e:
            self.err_count += 1
            logger.warning(f"[TokenObserver] 请求侧异常（已忽略）: {e}")

    # ---------- 钩子：响应侧 ----------
    @filter.on_llm_response()
    async def on_resp(self, event: AstrMessageEvent, resp: LLMResponse):
        if not self.enabled:
            return
        try:
            now = time.time()
            turn_id = self._turn_id(event)
            rec = None
            for k in list(self._pending):
                if k.startswith(turn_id + "|"):
                    rec = self._pending.pop(k)
                    break
            if rec is None:
                # 请求侧没抓到（比如插件后加载），只记响应能给的量
                rec = {"ts": now, "turn_id": turn_id, "umo_hash": umo_hash(event.unified_msg_origin or ""),
                       "platform": (event.get_platform_name() or "")[:24], "model": "unknown",
                       "sys_chars": None, "prompt_chars": None, "mem_chars": None,
                       "ctx_count": None, "ctx_chars": None, "prompt_prefix": "", "sys_prefix": "",
                       "session_type": ""}
                self.err_count += 0  # 记一次缺配对，不当作错误
            rec["latency"] = round(now - rec["ts"], 3)

            usage = getattr(resp, "usage", None)
            raw = getattr(resp, "raw_completion", None)
            raw_usage = getattr(raw, "usage", None) if raw is not None else None
            if usage is not None:
                rec["in_other"] = int(getattr(usage, "input_other", 0) or 0)
                rec["out_tok"] = int(getattr(usage, "output", 0) or 0)
                # 缓存字段：只有接口真的带 usage 明细时才认为可读
                if raw_usage is not None:
                    rec["in_cached"] = int(getattr(usage, "input_cached", 0) or 0)
                else:
                    rec["in_cached"] = None
                rec["usage_state"] = "ok"
            else:
                rec["usage_state"] = "unavailable"

            tools = list(getattr(resp, "tools_call_name", None) or [])
            rec["tool_calls"] = len(tools)
            rec["tools"] = ",".join(tools)[:120]
            if rec.get("model") in (None, "unknown") and raw is not None:
                m = getattr(raw, "model", None)
                if m:
                    rec["model"] = str(m)[:60]

            has_tool = bool(tools)
            rec["session_type"] = self._classify(
                event.unified_msg_origin or "", (rec.get("mem_chars") or 0) > 0 or (rec.get("mem_chars") and rec.get("mem_chars") > 0), has_tool)

            t = self._turns.get(turn_id)
            if t is None:
                t = {"turn_id": turn_id, "start_ts": rec["ts"], "end_ts": now,
                     "umo_hash": rec["umo_hash"], "platform": rec["platform"], "session_type": "",
                     "model": rec["model"], "req_count": 0, "in_other": 0, "in_cached": 0,
                     "out_tok": 0, "max_ctx_tokens": 0, "tool_calls": 0, "mem_chars": 0,
                     "has_mem": 0, "has_tool": 0, "usage_state": "ok", "has_cached": False}
                self._turns[turn_id] = t
            t["end_ts"] = now
            t["end"] = now
            if rec["usage_state"] == "ok":
                t["in_other"] += rec["in_other"] or 0
                t["out_tok"] += rec["out_tok"] or 0
                if rec["in_cached"] is not None:
                    t["in_cached"] += rec["in_cached"]
                    t["has_cached"] = True
            else:
                t["usage_state"] = "unavailable"
            t["tool_calls"] += rec["tool_calls"] or 0
            if rec["tool_calls"]:
                t["has_tool"] = 1
            t["session_type"] = self._classify(event.unified_msg_origin or "",
                                               bool(t["has_mem"]), bool(t["has_tool"]))

            self._psuh("req", rec)
            trow = dict(t)
            if not trow["has_cached"]:
                trow["in_cached"] = None
            trow.pop("has_cached", None)
            trow.pop("end", None)
            self._psuh("turn", trow)
        except Exception as e:
            self.err_count += 1
            logger.warning(f"[TokenObserver] 响应侧异常（已忽略）: {e}")

    # ---------- 查询命令 ----------
    @filter.command("tok")
    async def tok(self, event: AstrMessageEvent):
        try:
            args = (event.message_str or "").strip().split()
            sub = args[1] if len(args) > 1 else "今日"
            text = self.report(sub)
        except Exception as e:
            self.err_count += 1
            text = f"统计失败：{e}"
        yield event.plain_result(text)

    def _fmt(self, v):
        return "不可用" if v is None else f"{v:,}"

    def report(self, sub: str) -> str:
        now = time.time()
        if sub in ("今日", "今天", "day"):
            since, title = now - 86400, "近 24 小时"
        elif sub in ("昨日", "昨天"):
            since, title = now - 2 * 86400, "近 48 小时"
        elif sub.endswith("d") and sub[:-1].isdigit():
            since, title = now - int(sub[:-1]) * 86400, f"近 {sub[:-1]} 天"
        else:
            since, title = now - 86400, "近 24 小时"

        if sub == "状态":
            c = self.storage.count()
            first = time.strftime("%Y-%m-%d %H:%M", time.localtime(c["first_ts"])) if c["first_ts"] else "—"
            return (f"Token 观测 · 状态\n"
                    f"· 上下文采样 {c['reqs']:,} 条 · 轮次 {c['turns']:,} 条\n"
                    f"· 最早一条 {first}\n"
                    f"· 写入队列 {self._queue.qsize() if self._queue else 0} · 已落盘 {self.written:,}\n"
                    f"· 丢弃 {self.drop_count} · 异常 {self.err_count}\n"
                    f"· 保留策略 {'永久保留' if self.keep_days == 0 else str(self.keep_days) + ' 天'}\n"
                    f"· token 真值来源：AstrBot provider_stats（框架自身记账）")

        if sub == "导出":
            return self.export(since)

        days = self.storage.frame_daily(since)       # token 真值
        sess = self.storage.frame_by_session(since)
        tops = self.storage.frame_top_turns(since, 5)
        types = self.storage.by_type(since)          # 上下文构成
        rep = self.storage.repeat_injection(since, 5)
        ps = self.storage.prefix_stats(since)

        f_turns = sum(d["turns"] for d in days)
        f_in = sum(d["in_other"] or 0 for d in days)
        f_cached = sum(d["in_cached"] or 0 for d in days)
        f_out = sum(d["out_tok"] or 0 for d in days)
        f_total = f_in + f_cached
        c_reqs = sum(r["reqs"] for r in types)

        ls = [f"Token 观测 · {title}", ""]
        if f_turns:
            ls.append("一 · Token 真值（框架 provider_stats）")
            ls.append(f"· 对话轮次 {f_turns:,} · 输入 {f_in:,} · 缓存命中 {f_cached:,} · 输出 {f_out:,}")
            ls.append(f"· 输入合计 {f_total:,}，其中缓存占 {f_cached / f_total * 100:.1f}%" if f_total else "· 输入合计 0")
            daily_txt = " · ".join(f"{d['d'][5:]} {(d['in_other'] or 0) + (d['in_cached'] or 0):,}" for d in days[-7:])
            ls.append(f"· 按日（输入合计）：{daily_txt}")
        else:
            ls.append("一 · Token 真值：该时段 provider_stats 无记录")

        ls.append("")
        ls.append("二 · 上下文构成（本插件采样）")
        if c_reqs:
            ls.append(f"· 采样 {c_reqs:,} 次请求")
            for r in types:
                ls.append(f"· {r['session_type'] or '未分类'}：{r['reqs']} 次，"
                          f"平均 system {int(r['avg_sys'] or 0):,} 字 / prompt {int(r['avg_prompt'] or 0):,} 字，"
                          f"其中注入 {int(r['avg_mem'] or 0):,} 字")
        else:
            ls.append("· 该时段还没有采样，等他下一条消息进来就开始记")

        if sess:
            ls.append("")
            ls.append("三 · 按会话（真值）")
            for r in sess[:5]:
                tag = self._tag_of(r["umo"])
                ls.append(f"· {tag} · {r['provider_model'] or '?'} · {r['turns']} 轮 · "
                          f"输入 {(r['in_other'] or 0):,} + 缓存 {(r['in_cached'] or 0):,} · 峰值上下文 {(r['max_ctx'] or 0):,}")

        if tops:
            ls.append("")
            ls.append("四 · 单轮最贵 Top5（真值）")
            for r in tops:
                ts = time.strftime("%m-%d %H:%M", time.localtime(r["start_time"]))
                total = (r["in_other"] or 0) + (r["in_cached"] or 0)
                ls.append(f"· {ts} {r['provider_model'] or '?'} · 输入合计 {total:,}（缓存 {r['in_cached'] or 0:,}）· 输出 {r['out_tok'] or 0:,}")

        if rep:
            ls.append("")
            ls.append("五 · 重复出现的前缀（同一段 prompt 反复发送）")
            for r in rep:
                ls.append(f"· {r['prompt_prefix']} 出现 {r['n']} 次 · 注入 {r['mem_chars'] or 0} 字")

        if ps["reqs"]:
            ls.append("")
            ls.append(f"六 · 前缀指纹：{ps['reqs']:,} 次采样里 System 前缀 {ps['distinct_sys_prefix']} 种、"
                      f"Prompt 前缀 {ps['distinct_prompt_prefix']} 种")
        ls.append("")
        ls.append("口径：token 真值取框架逐轮记账，含工具循环每一步；上下文构成只在每轮首次请求采样。")
        return "\n".join(ls)

    def _tag_of(self, umo: str) -> str:
        tag = self.umo_tags.get(umo) or self.umo_tags.get(umo_hash(umo or ""))
        if tag:
            return f"项目·{tag}"
        if "FriendMessage" in (umo or ""):
            return "私聊"
        if "GroupMessage" in (umo or ""):
            return "群聊"
        return umo_hash(umo or "")

    def export(self, since: float) -> str:
        os.makedirs(self.export_dir, exist_ok=True)
        stamp = time.strftime("%Y%m%d_%H%M%S")
        p_ctx = os.path.join(self.export_dir, f"context_{stamp}.csv")
        rows = self.storage.export_rows(since)
        with open(p_ctx, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow([h for h, _ in CSV_HEADER])
            for r in rows:
                line = []
                for _, k in CSV_HEADER:
                    if k == "ts_human":
                        line.append(time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(r["ts"])))
                        continue
                    v = r[k] if k in r.keys() else ""
                    line.append("" if v is None else v)
                w.writerow(line)

        p_tok = os.path.join(self.export_dir, f"tokens_{stamp}.csv")
        trows = self.storage.frame_export(since)
        with open(p_tok, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(["时间", "会话", "模型", "agent 类型", "状态",
                        "输入 token(非缓存)", "缓存命中 token", "输出 token", "首 token 秒", "耗时秒"])
            for r in trows:
                w.writerow([
                    time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(r["start_time"])),
                    self._tag_of(r["umo"]), r["provider_model"] or "", r["agent_type"], r["status"],
                    r["token_input_other"], r["token_input_cached"], r["token_output"],
                    round(r["time_to_first_token"] or 0, 2),
                    round((r["end_time"] or 0) - (r["start_time"] or 0), 2),
                ])
        return (f"已导出两份：\n· 上下文构成 {len(rows):,} 行 → {p_ctx}\n"
                f"· Token 真值 {len(trows):,} 行 → {p_tok}")

