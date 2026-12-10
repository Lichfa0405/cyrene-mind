#!/usr/bin/env bash
# =============================================================================
# S2-05 · 回滚核对（只读，不做事）
#
# 只证两件事：
#   1. 旧插件目录在 Stage 2 全程没被动过 —— 它的独立运行是回滚的底；
#   2. Core 出问题时有一条能走通的退路 —— 关 shadow，旧插件照常干活。
#
# 本脚本不写文件、不启动/停止服务、不连数据库、不 push；只打印核对点。
# 每行 [ OK ] / [RISK] / [SKIP] 都可以原样粘进验收报告当证据。
#
# 用法：
#   bash tools/s2_rollback_check.sh
#   bash tools/s2_rollback_check.sh --plugin-dir /path/to/plugin --expect-plugin-head df39d6e
#   bash tools/s2_rollback_check.sh --strict      # 「未取证」也按不通过处理
#
# 退出码：0 = 全部核对通过；1 = 发现风险；2 = 有核对点未取证（不算通过）
# =============================================================================
set -uo pipefail

SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
REPO_DIR=$(cd -- "$SCRIPT_DIR/.." && pwd)
PLUGIN_DIR=${PLUGIN_DIR:-/root/astrbot-data/data/plugins/astrbot_plugin_cyrene_memory}
BACKUP_DIR=${BACKUP_DIR:-/root/backups}
EXPECT_PLUGIN_HEAD=""
STRICT=0

usage() {
  sed -n '3,17p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
  exit 0
}

while [ $# -gt 0 ]; do
  case "$1" in
    --plugin-dir) PLUGIN_DIR=${2:-}; shift 2 ;;
    --backup-dir) BACKUP_DIR=${2:-}; shift 2 ;;
    --repo) REPO_DIR=${2:-}; shift 2 ;;
    --expect-plugin-head) EXPECT_PLUGIN_HEAD=${2:-}; shift 2 ;;
    --strict) STRICT=1; shift ;;
    -h | --help) usage ;;
    *)
      printf '未知参数：%s（用 --help 看用法）\n' "$1" >&2
      exit 64
      ;;
  esac
done

OK=0
RISK=0
SKIP=0
PLUGIN_READY=0

section() { printf '\n── %s\n' "$*"; }
ok() {
  OK=$((OK + 1))
  printf '[ OK ] %s\n' "$*"
}
risk() {
  RISK=$((RISK + 1))
  printf '[RISK] %s\n' "$*"
}
skip() {
  SKIP=$((SKIP + 1))
  printf '[SKIP] %s\n' "$*"
}
note() { printf '       %s\n' "$*"; }
detail() { sed 's/^/       /'; }

printf '=== S2-05 回滚核对 · 只读 ===\n'
printf '仓库    : %s\n' "$REPO_DIR"
printf '旧插件  : %s\n' "$PLUGIN_DIR"
printf '备份目录: %s\n' "$BACKUP_DIR"

# --- A · 前提：旧插件目录本身 ------------------------------------------------
section 'A · 旧插件目录（回滚的底，全程只读）'
if [ ! -d "$PLUGIN_DIR" ]; then
  skip "A1 旧插件目录不存在：$PLUGIN_DIR"
  note '本机不是宿主环境，或插件已卸载。请在目标机重跑，或用 --plugin-dir 指定。'
elif [ ! -d "$PLUGIN_DIR/.git" ]; then
  risk "A1 目录存在但不是 git 仓库：$PLUGIN_DIR（版本与改动都无法核对）"
  PLUGIN_READY=1
else
  PLUGIN_HEAD=$(git --no-optional-locks -C "$PLUGIN_DIR" rev-parse --short HEAD 2>/dev/null)
  if [ -z "${PLUGIN_HEAD:-}" ]; then
    risk 'A1 旧插件是 git 仓库，但 HEAD 读不出来（仓库可能损坏）'
  else
    ok "A1 旧插件是 git 仓库，HEAD=$PLUGIN_HEAD"
    PLUGIN_READY=1
    if [ -n "$EXPECT_PLUGIN_HEAD" ]; then
      case "$PLUGIN_HEAD" in
        "$EXPECT_PLUGIN_HEAD"*) ok "A2 HEAD 与期望一致（$EXPECT_PLUGIN_HEAD）" ;;
        *) risk "A2 HEAD=$PLUGIN_HEAD，与期望的 $EXPECT_PLUGIN_HEAD 不一致（旧插件被动过？）" ;;
      esac
    else
      skip 'A2 未给 --expect-plugin-head，无法判断 HEAD 是否还在验收基线'
      note '建议验收时带上：--expect-plugin-head <回滚基线 commit>'
    fi
  fi
fi

# --- B · 旧插件未被改动 ------------------------------------------------------
section 'B · 旧插件未被改动（改了就没有「照常运行」可言）'
if [ "$PLUGIN_READY" -ne 1 ]; then
  skip 'B1–B5 跳过：A 段未就绪，改动状态无法核对'
else
  dirty=$(git --no-optional-locks -C "$PLUGIN_DIR" status --porcelain --untracked-files=no 2>/dev/null)
  if [ -z "$dirty" ]; then
    ok 'B1 已跟踪文件无改动（git status --porcelain 为空）'
  else
    risk "B1 旧插件已跟踪文件被改动：$(printf '%s\n' "$dirty" | wc -l | tr -d ' ') 个"
    printf '%s\n' "$dirty" | head -5 | detail
  fi

  missing=""
  for f in main.py storage.py metadata.yaml; do
    [ -f "$PLUGIN_DIR/$f" ] || missing="$missing $f"
  done
  if [ -z "$missing" ]; then
    ok 'B2 关键文件齐全（main.py / storage.py / metadata.yaml）'
  else
    risk "B2 关键文件缺失：$missing"
  fi

  leak=$(grep -rInE --include='*.py' '(^|[[:space:]])(from|import)[[:space:]]+cyrene_mind' \
    --exclude-dir=.venv --exclude-dir=__pycache__ "$PLUGIN_DIR" 2>/dev/null | head -5)
  if [ -z "$leak" ]; then
    ok 'B3 插件代码未 import Core（cyrene_mind），两者仍然独立'
  else
    risk 'B3 插件代码里出现 cyrene_mind 导入（旧插件被 Core 污染，回滚会连带）'
    printf '%s\n' "$leak" | detail
  fi

  if [ -d "$PLUGIN_DIR/cyrene_mind" ]; then
    risk 'B4 插件目录里出现 cyrene_mind 包副本（Core 被塞进旧插件）'
  else
    ok 'B4 插件目录没有 Core 包副本'
  fi

  if [ ! -d "$BACKUP_DIR" ]; then
    skip "B5 备份目录不存在：$BACKUP_DIR（换包回退缺物证）"
  else
    latest=$(ls -t "$BACKUP_DIR"/cyrene_plugin_*.tgz "$BACKUP_DIR"/plugin_*.tar.gz 2>/dev/null | head -1)
    if [ -z "${latest:-}" ]; then
      risk "B5 备份目录存在但没有任何插件备份包：$BACKUP_DIR（无法换包回退）"
    else
      ok "B5 存在可用备份包：$latest"
      note "体积 $(du -h "$latest" 2>/dev/null | cut -f1)，时间 $(date -r "$latest" '+%Y-%m-%d %H:%M' 2>/dev/null)"
    fi
  fi
fi

# --- C · 旧插件运行态 --------------------------------------------------------
section 'C · 旧插件运行态（回退的验收判据是它还在干活）'
runner=$(pgrep -af 'astrbot run' 2>/dev/null | head -2)
if [ -n "${runner:-}" ]; then
  ok 'C1 检测到 AstrBot 进程'
  printf '%s\n' "$runner" | detail
  note "日志活动量：$(grep -c '\[Cyrene Memory\]' /var/log/astrbot/astrbot.log 2>/dev/null || printf '日志不可读')"
else
  skip 'C1 本机没有 AstrBot 进程，运行态无法取证'
  note '回滚核对必须在宿主环境执行；开发机跑只能证明 A/B 段。'
fi

# --- D · Core 侧退路：关 shadow 即回到旧插件 ---------------------------------
section 'D · Core 侧退路（关 shadow → 旧插件照常，STAGE2_PLAN §4.5）'
CORE_SRC="$REPO_DIR/src/cyrene_mind"
shadow_files=$(grep -rIl --include='*.py' -e shadow "$CORE_SRC" 2>/dev/null | head -5)
if [ ! -d "$CORE_SRC" ]; then
  skip "D1 未找到 Core 源码：$CORE_SRC（--repo 指错了？）"
elif [ -z "${shadow_files:-}" ]; then
  skip 'D1 Core 侧还没有 shadow 开关（S2-04 未合入），退路无从核对'
  note 'S2-04 合入后重跑本节；此时 DoD 5 只能记「未取证」。'
else
  ok 'D1 找到 shadow 相关实现'
  printf '%s\n' "$shadow_files" | detail

  # 允许省略号式的类型标注：shadow_mode: bool = True / "shadow_mode": true
  shadow_on_re='shadow[a-z_]*[[:space:]]*(:[^=]{0,40})?=[[:space:]]*(true|1|"on")'
  on_hits=$(grep -nEi "$shadow_on_re" $shadow_files 2>/dev/null | head -5)
  if [ -z "${on_hits:-}" ]; then
    ok 'D2 shadow 未见默认开启的赋值（默认应为关闭）'
  else
    risk 'D2 疑似 shadow 默认开启：Core 会直接接管比对，回退必须先改配置'
    printf '%s\n' "$on_hits" | detail
  fi

  write_re='\.(save_memory|append_event)[[:space:]]*\('
  write_hits=$(grep -nE "$write_re" $shadow_files 2>/dev/null | head -5)
  if [ -z "${write_hits:-}" ]; then
    ok 'D3 shadow 路径未见 save_memory / append_event 调用（不落库）'
  else
    risk 'D3 shadow 路径出现写库调用：违反「只比对、不接管、不落库」'
    printf '%s\n' "$write_hits" | detail
  fi
fi

# 优先用仓库自己的虚拟环境，它才装了 cyrene_mind；否则退回系统 python3。
PY=${PY:-$REPO_DIR/.venv/bin/python}
[ -x "$PY" ] || PY=$(command -v python3 2>/dev/null || true)
core_loc=$(cd "$REPO_DIR" && "$PY" -c \
  'import pathlib, cyrene_mind; print(pathlib.Path(cyrene_mind.__file__).resolve())' 2>/dev/null | head -1)
if [ -z "${core_loc:-}" ]; then
  skip 'D4 当前解释器里 import 不到 cyrene_mind（未安装），安装位置无法核对'
elif [ "${core_loc#"$PLUGIN_DIR"}" != "$core_loc" ]; then
  risk "D4 Core 装在旧插件目录内：$core_loc（卸载 Core 会连带弄坏旧插件）"
else
  ok "D4 Core 装在插件目录之外：$core_loc"
fi

dep_hits=$(grep -rInE --include='requirements*.txt' --include='metadata.yaml' -e 'cyrene[-_]mind' \
  "$PLUGIN_DIR" 2>/dev/null | head -5)
if [ "$PLUGIN_READY" -ne 1 ]; then
  skip 'D5 旧插件依赖清单不可读，跳过'
elif [ -z "${dep_hits:-}" ]; then
  ok 'D5 旧插件依赖清单里没有 cyrene-mind（回退时无需先卸依赖）'
else
  risk 'D5 旧插件依赖了 cyrene-mind：Core 出问题会连带旧插件起不来'
  printf '%s\n' "$dep_hits" | detail
fi

# --- E · 回退顺序（打印核对点，不做动作） -----------------------------------
section 'E · 回退顺序与每步核对点（本脚本不执行，按序人工核对）'
cat <<'CHECKLIST'
 1 冻结现场   记录旧插件 HEAD 与 Core 分支/commit；确认没人正在改插件目录
              核对点：A/B 段全绿。若不绿，先查清是谁改的，别急着回退
 2 关 shadow   把 Core 的 shadow 开关置 false（或卸载 cyrene 插件），不停旧插件
              核对点：回复仍由旧插件产生；Core 不再执行 recall 比对
              判据：shadow=false 时 Core 不接管回复、不写库（§4.5）
 3 旧插件照常 AstrBot 进程存活、日志里 [Cyrene Memory] 活动持续增长、无 ImportError
              核对点：tail -n 200 <astrbot.log> | grep -c '\[Cyrene Memory\]'
 4 换包（兜底）只有第 3 步仍失败才做：用 B5 的备份覆盖、compileall、重启
              核对点：包内 HEAD 与文件名一致、compileall 通过
              判据：换包不可逆，按 AGENT_RULES 9.2 需人工批准后才执行
 5 回滚后复查 git -C <plugin> status 为空、HEAD 与第 1 步记录一致、依赖未被改动
 6 留证       把 A–D 段输出原文粘进 docs/STAGE2_ACCEPTANCE.md 的回滚一节
              「我记得跑过」不算证据；要命令原文与时间
CHECKLIST

# --- F · 汇总 ---------------------------------------------------------------
printf '\n── 汇总\n'
printf '通过 %d · 风险 %d · 未取证 %d\n' "$OK" "$RISK" "$SKIP"
if [ "$RISK" -gt 0 ]; then
  printf '退出码 1：发现风险。先处理 [RISK] 项 —— 它不是「差一点通过」。\n'
  exit 1
fi
if [ "$SKIP" -gt 0 ]; then
  if [ "$STRICT" -eq 1 ]; then
    printf '退出码 1：--strict 下「未取证」按风险处理（%d 项）。\n' "$SKIP"
    exit 1
  fi
  printf '退出码 2：%d 项未取证，未取证不算通过；在宿主环境补齐后重跑。\n' "$SKIP"
  exit 2
fi
printf '退出码 0：全部核对通过。\n'
exit 0
