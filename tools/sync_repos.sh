#!/usr/bin/env bash
# 三仓对等校验与同步。GitHub 当工作台，Gitee 当定稿库。
#
#   tools/sync_repos.sh --check     只报状态，不动任何东西
#   tools/sync_repos.sh --verify    跑三绿（pytest / ruff / mypy）
#   tools/sync_repos.sh --pull-gh   把 github/main 拉进本地 main（仅允许快进），过三绿后推三仓
#   tools/sync_repos.sh --push      本地 main 推三仓（Gitee / GitHub / 本机 Gitea）
#   tools/sync_repos.sh --branches  列出各远端分支并标注是否已并入 main
#
# 铁律：只要不是快进，脚本一律拒绝并退出 2。绝不自动 merge 或 rebase。

set -euo pipefail
cd "$(dirname "$0")/.."

MODE="${1:---check}"
REMOTES=(gitee github origin)
SUBURL="https://github.com/Lichfa0405/astrbot_plugin_cyrene_memory.git"
SUBPIN_EXPECTED="964036ef683f94c30aa36024c5ab1870c79b5984"

hr() { printf '%s\n' "------------------------------------------------------------"; }

sha_of() { # $1=remote
  case "$1" in
    local) git rev-parse main ;;
    *)     timeout 40 git ls-remote --exit-code "$1" refs/heads/main 2>/dev/null | awk '{print $1}' ;;
  esac
}

check() {
  echo "时间：$(TZ=Asia/Shanghai date -Iseconds)"
  hr
  local base="" result=0
  for r in local "${REMOTES[@]}"; do
    local s
    if ! s=$(sha_of "$r"); then
      printf '%-8s ✗ 取不到（网络或权限问题）\n' "$r"
      result=1
      continue
    fi
    [ -z "$base" ] && base="$s"
    if [ "$s" = "$base" ]; then
      printf '%-8s %s  ✓ 一致\n' "$r" "${s:0:8}"
    else
      printf '%-8s %s  ✗ 与基线不一致\n' "$r" "${s:0:8}"
      result=1
    fi
  done
  hr
  echo "子模块 cyrene-memory"
  local sub_local sub_remote sub_pin
  sub_local=$(git -C cyrene-memory rev-parse HEAD 2>/dev/null || echo "未初始化")
  sub_remote=$(timeout 40 git ls-remote "$SUBURL" refs/heads/main 2>/dev/null | awk '{print $1}' || true)
  echo "  本地 HEAD     ${sub_local:0:12}"
  sub_pin=$(git ls-tree main cyrene-memory | awk '{print $3}')
  echo "  主仓锁定指针  ${sub_pin:0:12}"
  echo "  GitHub main   ${sub_remote:0:12}"
  if [ "$sub_local" = "$SUBPIN_EXPECTED" ] && [ "$sub_remote" = "$SUBPIN_EXPECTED" ] && [ "$sub_pin" = "$SUBPIN_EXPECTED" ]; then
    echo "  ✓ 三方一致，钉在 964036e"
  else
    echo "  ✗ 存在不一致，需要人工确认"
    result=1
  fi
  return "$result"
}

verify() {
  local venv="${1:-$PWD/.venv}"
  echo "== pytest =="
  PYTHONPATH=src "$venv/bin/python" -m pytest -q 2>&1 | tail -3 || return $?
  echo "== ruff =="
  "$venv/bin/ruff" check src tests 2>&1 | tail -3 || return $?
  echo "== mypy =="
  "$venv/bin/mypy" src 2>&1 | tail -3 || return $?
}

verify_commit() (
  local commit="$1" venv="$PWD/.venv" worktree
  worktree=$(mktemp -d)
  trap 'git worktree remove "$worktree" 2>/dev/null || rmdir "$worktree" 2>/dev/null || true' EXIT
  git worktree add --detach "$worktree" "$commit"
  (cd "$worktree" && verify "$venv")
)

pull_gh() {
  if [ "$(git symbolic-ref --quiet --short HEAD || true)" != main ] ||
     [ -n "$(git status --porcelain)" ]; then
    echo "请从干净的本地 main 工作树执行。"
    return 1
  fi
  git fetch -q github --prune
  local loc gh
  loc=$(git rev-parse main); gh=$(git rev-parse github/main)
  echo "本地 main  ${loc:0:8}"
  echo "github/main ${gh:0:8}"

  if [ "$loc" = "$gh" ]; then
    echo "已一致，无需拉取"
  elif git merge-base --is-ancestor "$loc" "$gh"; then
    echo "快进：本地 main → github/main"
    verify_commit "$gh"
    git merge --ff-only "$gh"
  elif git merge-base --is-ancestor "$gh" "$loc"; then
    echo "本地领先 github；请按验收流程使用 --push。"
    return 1
  else
    echo "✗ 已分叉，脚本不处理。请人工决定："
    git log --oneline --left-right main...github/main | head -20
    exit 2
  fi
  push_all
}

push_all() {
  local result=0
  for r in "${REMOTES[@]}"; do
    echo "→ push $r"
    if ! timeout 90 git push "$r" main:main 2>&1 | tail -1; then
      echo "  ✗ push $r 失败"
      result=1
    fi
  done
  echo
  check || result=1
  return "$result"
}

branches() {
  echo "=== 各远端分支（是否已并入 main） ==="
  for b in $(git ls-remote --heads gitee | awk '{print $2}' | sed 's|refs/heads/||'); do
    [ "$b" = "main" ] && continue
    git fetch -q gitee "+refs/heads/$b:refs/remotes/gitee/$b" 2>/dev/null || true
    if git merge-base --is-ancestor "refs/remotes/gitee/$b" main 2>/dev/null; then
      echo "已并入  $b  $(git rev-parse --short refs/remotes/gitee/$b)"
    else
      echo "未并入  $b  $(git rev-parse --short refs/remotes/gitee/$b)"
    fi
  done
  echo
  echo "github 分支："
  timeout 40 git ls-remote --heads github | awk '{print "  " $2}' | sed 's|refs/heads/||'
}

case "$MODE" in
  --check)    check; exit $? ;;
  --verify)   verify; exit $? ;;
  --pull-gh)  pull_gh; exit $? ;;
  --push)     push_all; exit $? ;;
  --branches) branches; exit $? ;;
  *) echo "用法: $0 [--check|--verify|--pull-gh|--push|--branches]"; exit 1 ;;
esac
