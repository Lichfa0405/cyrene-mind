#!/usr/bin/env bash
# 换包演练 · C 段（重启之后跑）
# 目标：确认旧插件重启后照常工作，没有 ImportError，且日志里记忆活动仍在增长
set -uo pipefail

PLUGIN=/root/astrbot-data/data/plugins/astrbot_plugin_cyrene_memory
LOG=/var/log/astrbot/astrbot.log

echo "=== 1 进程 ==="
pgrep -af "astrbot run" | head -3 || echo "[RISK] 没找到 astrbot 进程"

echo "=== 2 插件目录状态 ==="
git -C "$PLUGIN" log --oneline -1
echo "status: [$(git -C "$PLUGIN" status --porcelain | wc -l) 条改动]"

echo "=== 3 启动日志 ==="
tail -n 400 "$LOG" | grep -iE "astrbot_plugin_cyrene_memory|ImportError|Traceback|加载失败|error" | tail -10

echo "=== 4 记忆活动计数（前后对比）==="
for n in 200 1000; do
  echo "最近 $n 行出现 [Cyrene Memory] 次数: $(tail -n $n "$LOG" | grep -c '\[Cyrene Memory\]')"
done

echo "=== 5 结论判据 ==="
echo "· 进程在、目录干净、启动日志无 Traceback/ImportError → 通过"
echo "· 记忆活动计数不是 0 → 旧插件仍在干活"
