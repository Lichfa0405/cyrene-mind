#!/bin/bash
# F-04 真机换包回滚演练 v3：964036e（新版） ↔ df39d6e（旧版）
# 由 systemd 独立单元运行，不在 AstrBot 沙箱内，AstrBot 重启不会带走本脚本
set -uo pipefail

P=/root/astrbot-data/data/plugins/astrbot_plugin_cyrene_memory
LOG=/var/log/astrbot/astrbot.log
OUT=/root/f04_rollback_drill.log
BK=/root/backups
START_CMD="export PATH=\"/root/.local/share/uv/tools/astrbot/bin:/root/.local/bin:\$PATH\"; cd /root/astrbot-data && astrbot run"

: > "$OUT"
log() { echo "[$(date '+%H:%M:%S')] $*" >> "$OUT"; sync; }
beat() { echo "[$(date '+%H:%M:%S')] ..心跳 $*" >> "$OUT"; }

stop_astrbot() {
  screen -S astrbot -X quit 2>/dev/null || true
  for i in $(seq 1 40); do
    pgrep -f "astrbot run" >/dev/null 2>&1 || return 0
    sleep 1
  done
  pkill -f "astrbot run" 2>/dev/null || true
  sleep 3
  return 0
}

start_astrbot() {
  screen -dmS astrbot bash -l -c "source ~/.bashrc 2>/dev/null; $START_CMD >> '$LOG' 2>&1"
}

verify() {
  # 判定口径：插件是否在生产日志里打出自己的活动（[Cyrene Memory] ...）
  # 注意：不要用 /proc/<pid>/fd 找库文件——插件按调用开合连接，常驻句柄不存在，
  # 旧判定口径会给出假阴性（2026-12-03 实测踩过）。
  local label="$1" deadline=$(( $(date +%s) + 100 )) pid="" hits=0 line0
  line0=$(wc -l < "$LOG" 2>/dev/null || echo 0)
  while [ "$(date +%s)" -lt "$deadline" ]; do
    pid=$(pgrep -f "astrbot run" | head -1)
    hits=$(tail -n +$((line0 + 1)) "$LOG" 2>/dev/null | grep -c "\[Cyrene Memory\]")
    if [ -n "${pid:-}" ] && [ "$hits" -gt 0 ]; then break; fi
    beat "$label 等待中 pid=${pid:-无} 插件活动=$hits"
    sleep 4
  done
  if [ -n "${pid:-}" ] && [ "$hits" -gt 0 ]; then
    local errs
    errs=$(tail -n +$((line0 + 1)) "$LOG" | grep -cE "ImportError|ModuleNotFoundError")
    log "$label: 成功 PID=$pid 插件日志活动 $hits 行，导入错误 $errs 行"
    tail -n +$((line0 + 1)) "$LOG" | grep "\[Cyrene Memory\]" | head -2 >> "$OUT"
    return 0
  fi
  log "$label: 失败 pid=${pid:-无} 插件活动=$hits"
  tail -n 25 "$LOG" >> "$OUT"
  return 1
}

log "=== 演练开始 v3 $(date +%Y%m%d_%H%M%S) ==="
cd "$P" || { log "插件目录不存在"; exit 1; }
if [ -n "$(git status --porcelain)" ]; then log "工作区不干净，终止"; exit 2; fi
log "起点 HEAD=$(git rev-parse --short HEAD)"

mkdir -p "$BK"
tar czf "$BK/cyrene_plugin_964036e_$(date +%H%M%S).tgz" --exclude=.git -C "$(dirname "$P")" "$(basename "$P")" 2>/dev/null
log "备份完成"

log "步骤1 暂停守护"
systemctl stop astrbot-guardian >/dev/null 2>&1 || log "守护 stop 返回非零"
systemctl mask --runtime astrbot-guardian >/dev/null 2>&1 || log "守护 mask 失败"
log "守护状态: $(systemctl is-active astrbot-guardian 2>/dev/null || echo unknown)"
beat "守护处理后"

log "步骤2 停 AstrBot"
stop_astrbot
log "AstrBot 已停止（残留进程数 $(pgrep -fc 'astrbot run' 2>/dev/null || echo 0)）"
beat "停服完成"

log "步骤3 换到旧版 df39d6e"
git checkout -q df39d6e 2>/dev/null || log "checkout 旧版失败"
log "当前版本 $(git rev-parse --short HEAD)"
start_astrbot
log "已发起启动（旧版）"
verify "旧版" && OLD_OK=1 || OLD_OK=0
beat "旧版验证结束 OLD_OK=${OLD_OK:-0}"

log "步骤4 恢复新版 964036e"
stop_astrbot
git checkout -q 964036e 2>/dev/null || log "checkout 新版失败"
log "当前版本 $(git rev-parse --short HEAD)"
start_astrbot
log "已发起启动（新版）"
verify "新版" && NEW_OK=1 || NEW_OK=0
beat "新版验证结束 NEW_OK=${NEW_OK:-0}"

log "步骤5 恢复守护"
systemctl unmask --runtime astrbot-guardian >/dev/null 2>&1 || true
systemctl start astrbot-guardian >/dev/null 2>&1 || log "守护启动返回非零"
log "守护状态: $(systemctl is-active astrbot-guardian 2>/dev/null || echo unknown)"

FINAL=$(cd "$P" && git rev-parse --short HEAD)
log "最终版本 $FINAL"
log "结论: 旧版 $([ "${OLD_OK:-0}" = 1 ] && echo 通过 || echo 失败) / 新版 $([ "${NEW_OK:-0}" = 1 ] && echo 通过 || echo 失败)"
log "=== 演练结束 ==="
