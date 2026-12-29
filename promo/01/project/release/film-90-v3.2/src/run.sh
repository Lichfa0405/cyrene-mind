#!/usr/bin/env bash
# Cyrene V3.1 R2 一键复跑：A 段修正 + 剩余镜头草稿
# 依赖：../../_tmp/venv（websocket-client/PIL/numpy/imageio-ffmpeg）
#       /workspace/Cyrene-Promo/repo 内 chrome-headless-shell（只读引用）
# 用法：bash run.sh [A|B|all]
set -euo pipefail
cd "$(dirname "$0")"
PY=../../_tmp/venv/bin/python
MODE="${1:-all}"

echo "== build pages =="
$PY build_a.py
$PY build_b.py
$PY - <<'EOF'
import json
m = json.load(open("work/manifest.json"))
mb = json.load(open("work/manifest-b.json"))
m.update(mb)
json.dump(m, open("work/manifest.json", "w"), ensure_ascii=False, indent=1)
EOF

if [ "$MODE" = "A" ] || [ "$MODE" = "all" ]; then
  echo "== render A (420 frames) =="
  $PY render.py video A
  echo "== encode A =="
  $PY encode.py A
fi

if [ "$MODE" = "B" ] || [ "$MODE" = "all" ]; then
  echo "== render remaining shots =="
  for s in 04 05 06 07 08 10 11 12 13 14 15; do
    $PY render.py video "$s"
  done
  echo "== encode remaining =="
  $PY encode.py 04 05 06 07 08 10 11 12 13 14 15
fi

echo "== checks =="
$PY checks.py
echo "done."
