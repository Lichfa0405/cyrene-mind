#!/usr/bin/env bash
# 换包演练 · A 段（可随时跑，不重启、不停服）
# 目标：证明「用备份包覆盖插件目录」这个动作本身是安全且内容一致的
set -uo pipefail

PLUGIN=/root/astrbot-data/data/plugins/astrbot_plugin_cyrene_memory
BASE_TGZ=/root/backups/cyrene_plugin_964036e_133657.tgz
STAMP=$(date +%Y%m%d_%H%M%S)
FRESH=/root/backups/cyrene_plugin_pre_drill_${STAMP}.tgz
PY=/root/.local/share/uv/tools/astrbot/bin/python

echo "=== 0 现场冻结 ==="
git -C "$PLUGIN" log --oneline -1
echo "status: [$(git -C "$PLUGIN" status --porcelain | wc -l) 条改动]"

echo "=== 1 先给现网再打一份（防演练用的包本身有问题）==="
tar czf "$FRESH" -C /root/astrbot-data/data/plugins astrbot_plugin_cyrene_memory
ls -lh "$FRESH"; sha256sum "$FRESH"

echo "=== 2 备份包完整性 ==="
sha256sum "$BASE_TGZ"
tar tzf "$BASE_TGZ" | wc -l

echo "=== 3 解到临时目录，与现网逐文件比对 ==="
TMP=$(mktemp -d /tmp/repack.###X)
tar xzf "$BASE_TGZ" -C "$TMP"
DIFF=$(diff -rq "$TMP/astrbot_plugin_cyrene_memory" "$PLUGIN" \
        -x .git -x __pycache__ -x '*.pyc' -x data -x '*.db' 2>&1)
if [ -z "$DIFF" ]; then
  echo "[ OK ] 备份包内容与现网目录完全一致（0 处差异）"
else
  echo "[RISK] 存在差异，覆盖前必须查清："; echo "$DIFF" | head -20
fi

echo "=== 4 编译校验 ==="
"$PY" -m compileall -q "$TMP/astrbot_plugin_cyrene_memory" && echo "[ OK ] compileall 通过" || echo "[RISK] 编译失败"

echo "=== 5 覆盖演练（不重启）==="
tar xzf "$BASE_TGZ" -C /root/astrbot-data/data/plugins
echo "覆盖后 git status: [$(git -C "$PLUGIN" status --porcelain | wc -l) 条改动]"
echo "覆盖后 HEAD: $(git -C "$PLUGIN" rev-parse --short HEAD)"

echo
echo "A 段结束。需要重启才能验证运行态，见 B 段说明。"
rm -rf "$TMP"
