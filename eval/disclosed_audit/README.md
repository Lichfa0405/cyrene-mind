# 公开召回复核：暂缓，未启用新盲测

**结论：HOLD。** [#4](https://github.com/Lichfa0405/cyrene-mind/pull/4) 在一道原本能找全证据的题里删掉了新场地。按逐题不退步的规则，本轮没有候选进入新盲测，不能提议上线。这里测的是送给模型的证据，不是模型的最终回答。

| 已公开数据 | 原始 Top 2 | #4 过滤后 | 改善 | 退步 |
|---|---:|---:|---:|---:|
| #2 开发集 | 76/100 | 92/100 | 16 | 0 |
| #4 专项题 | 8/16 | 16/16 | 8 | 0 |
| #2 已披露旧题 | 8/12 | 9/12 | 2 | 1 |

退步项是旧题 `syn-hold-v1-reschedule`：“晚霞放映会现在几点开始，在哪个厅？” 原始证据含新时间和新场地。#4 只识别出“几点”，把复合问题当成单一时间问题，留下“八点”却丢掉“云雀厅”。旧题证据从零开始编号，因此原始位置是 `[1, 2]`，保留 `[1]`，必需证据损失 `[2]`。其余 127 项没有新增必需证据损失。

## 证据和边界

- 基线：[公开 #2](https://github.com/Lichfa0405/cyrene-mind/commit/5ae06a21ce5c83fd98fa7d8bc1bbe705d00587f9)。`baseline_cycle.json` 是原始 `eval.iteration_cycle` 输出。该历史实验选的是 `neutral-char`，开发集 76→79，旧 12 题 8→8。它的 `holdout` 字段仅指**已披露的旧题**，与新盲测无关。
- 诊断对象：[公开 #4](https://github.com/Lichfa0405/cyrene-mind/commit/99c2cc06f48c62f889c8d92db3b344534be34246)。只复用它的过滤函数和 16 项公开题定义，不调用其判题逻辑。对每题单独构造内存仓库，经 #2 的 `MemoryApplicationService.recall` 和 `PIPELINE_CONFIG` 取一次 Top 2，原始及过滤后共享同一批对象。
- `disclosed_receipt.json` 记录 128 项的公开标签、结果和证据位置，不含题文或原始来源。正例要求全部必需记录和来源齐全、无标记冲突项；无害附加项不扣分。拒答题必须为空。每题都加入异主体干扰项，检查排名、来源过滤、渲染文本、引用绑定和返回对象顺序。只允许从原结果中删除，不得改写、复制或调序。任一审计异常即中止，不生成通过回执。本次未发现这些异常。
- 两组开发题均须有改善，且三组均不得有退步或审计异常，才有提名资格。提名不等于通过。文件 `blind_seal.json` 仅记录冻结时刻、摘要和**零提名、未运行**。冻结提交为独立本地来源标记，公开复核不依赖该 Git 对象。哈希可核对字节，不是可信时间戳、签名或运行与否的第三方证明。新题、答案和评分代码均未公开。
- 此处无模型请求、生产数据、插件接线或默认配置改动。审核未通过，保持原配置即可。撤回本次增量只需撤回该审计提交。

## 离线核验

Python 3.12，在仓库根目录运行。不需要 #4、私有材料或联网。核验归档摘要、逐题位置、前后得分、分组及判定，按 #4 格式重建开发端输出并比对 SHA-256。**这一步不重跑召回。**

```bash
python -B -m eval.disclosed_audit.verify
PYTHONPATH=src python -B -m pytest -q tests/test_disclosed_audit.py
```

## 从公开版本重放

仅使用可信的公开 Git 对象和本目录。在本地已有下述两个对象时执行；缺任一对象时请先从上述公开仓库取得对应提交。脚本只在新建的临时目录展开，不改当前工作树。三次 `cmp` 都应静默成功。保留 LF 行尾，尤其是 JSON 和 Python 源码。

```bash
set -eu
base=5ae06a21ce5c83fd98fa7d8bc1bbe705d00587f9
head=99c2cc06f48c62f889c8d92db3b344534be34246
d=$(mktemp -d)
mkdir "$d/base" "$d/head"
git archive "$base" src eval | tar -x -C "$d/base"
git archive "$head" src eval | tar -x -C "$d/head"
cp -R eval/disclosed_audit "$d/head/eval/"
(cd "$d/base"; PYTHONPATH=src python -B -m eval.iteration_cycle) > "$d/base.json"
cmp "$d/base.json" eval/disclosed_audit/baseline_cycle.json
(cd "$d/head"; PYTHONPATH=src python -B -m eval.evidence_dev) > "$d/dev.json"
(cd "$d/head"; PYTHONPATH=src python -B -m eval.disclosed_audit.replay) > "$d/independent.json"
cmp "$d/independent.json" eval/disclosed_audit/disclosed_receipt.json
python -B -c 'import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest())' "$d/dev.json" > "$d/actual.sha"
python -B -c 'import json; print(json.load(open("eval/disclosed_audit/blind_seal.json"))["dev_receipt_sha256"])' > "$d/expected.sha"
cmp "$d/actual.sha" "$d/expected.sha"
```

复核时，开发端输出摘要是 `9ab33d358d70ce0d5359f1371b7bbe3ae44fdf5c4830baf69e374997548aef3f`，独立逐题回执摘要是 `861dcef1d6842d726e0ecf6ab6b2ff0c23a263297e7795a1415ed9a3bd2b7b59`。公开材料只能作回归证据，不能再次当盲测使用。
