# 有人监督的离线演练：先看停在哪里

**当前候选：HOLD。** 协调者确实手动转交了一次任务，原生外部 Agent 返回了两份文件的建议补丁。但当时没有可用的执行环境。它没有检出、落盘、提交或跑测试。独立评估只确认材料不齐，未对候选质量作结论。不能据此试用或合并。

下面是复跑入口和预期结果，**不是运行记录**。本稿尚未在干净检出中运行。执行者的原始失败回执不可覆盖；将来验证同一份补丁，要另记验证人、提交、测试和评估结果。

## 从两份干净源码复跑

使用 Python 3.12+（含 SQLite）、Linux 和支持 `git init --object-format=sha1` 的 Git。无需安装项目、模型、AstrBot 或网络。两仓都要含本批增量，只有基线不够：

- [Mind #6 基线](https://github.com/Lichfa0405/cyrene-mind/commit/b177df7abce843211305a4182727f3f5c5f6e735) ＋ 状态账本、独立复核器、只读审核卡、隔离演练、原始转交材料和本入口。**不要**在此复跑树上套用待审补丁。
- [Memory #7 基线](https://github.com/Lichfa0405/cyrene-memory/commit/86ce73ea414d38864383d0a5bc6edc3bbcb5c8ed) ＋ [#6 的分段辅助文件](https://github.com/Lichfa0405/cyrene-memory/blob/32576667e96fc68095d0487ad27ecdf889197526/experiments/handoff_segments.py) 和任务看板桥接。不要指向已安装的插件目录。
- [依赖锁](../eval/supervision_integration/dependencies.json) 固定两仓实际读取的每个文件及 SHA-256。校验的是内容，不是分支名、签名或身份。目录可改名，换行须为 LF。缺文件、散列不符、路径穿越、符号链接均阻断。仅把清单内经过校验的字节复制到临时目录后导入，忽略额外模块、配置、缓存和数据库。

在 Mind 根目录运行，按需改第二个仓库的位置：

```sh
python3.12 -ISB eval/supervision_integration/run.py --memory ../cyrene-memory
```

标准输出就是证据索引。要保存时可在命令末尾加 `> /tmp/cyrene-chain.json`（选择尚不存在的文件）。退出码 0 只表示演练复现了预期的阻断，**不表示候选通过**。退出码非零或缺少完整索引都按未完成处理。测试入口：`python3.12 -m pytest -q tests/test_supervision_integration.py`（开发环境另需 pytest）。

## 证据索引：各段不可互相代替

| JSON 的 evidence 字段 | 实际入口 | 复跑时核对 |
| --- | --- | --- |
| `regression_and_restart` | SYNTHETIC，公开旧集的 score-floor 负对照 | 子进程登记、模拟领取一次、写回执后退出。父进程重开 SQLite，只续评估，不重派；旧题退步必须 no_go，暂停看板，迟到写入冲突。原始结果见 replay，审核材料见 card。 |
| `task_board` | SYNTHETIC，临时任务库 | 检查重名、跨账号、关闭任务、旧版本覆盖。仅测试宿主预先确认的合成身份，不声称所有旧写入口已受保护。 |
| `manual_relay` | NATIVE_AGENT_MANUAL_RELAY，复跑只读原始材料 | [任务](../eval/supervised_execution/ticket.json) · [转交记录](../eval/supervised_execution/authorization.json) · [回执](../eval/supervised_execution/receipt.json) · [日志](../eval/supervised_execution/checks.log) · [原补丁](../eval/supervised_execution/patch.json) · [独立缺证记录](../eval/supervised_execution/evidence.json)。检查绑定、重新得出 hold，不执行补丁，不补造 SQLite 领取。 |
| `scratch_trial_rollback` | SYNTHETIC，另一份独立 Git 夹具 | 只用两段固定文本演示拒绝、失效、试用、暂停、回退和重新读审计记录。不是候选试用，不代表人工批准。 |
| `cyrene_direct_dispatch`、`isolated_astrbot`、`production` | NOT_RUN | 入口不提供外部派发、宿主、上线或自动批准选项。 |

转交记录中的“允许派发”只描述当时一次手动转交，角色名是协调者别名，不是签名、重试许可或上线审批。两条链的身份、数据库、回执和审核卡分开；合成领取编号、演练到期时间和相关指纹每次可能不同。重启演示只覆盖“回执已落盘、评估尚未开始”的进程边界，不覆盖任意时刻断电、跨库原子性或真实运行时重启。

## 取回原补丁（可选，不应用）

从 Mind 根目录运行，只新建一个临时文件。先复算哈希，不能沿用原日志中尚未执行的命令当作成功证据。

```sh
python3.12 -ISB - <<'PY'
import hashlib, json, tempfile
from pathlib import Path
p = Path("eval/supervised_execution")
data = "\n".join(json.loads((p / "patch.json").read_bytes())["lf_lines"]).encode()
receipt = json.loads((p / "receipt.json").read_bytes())
if hashlib.sha256(data).hexdigest() != receipt["patch_sha256"]:
    raise SystemExit("补丁内容不符")
with tempfile.NamedTemporaryFile(suffix=".diff", delete=False) as out:
    out.write(data)
    print(out.name)
PY
```

## 还缺什么

1. 工程方先从干净检出实际跑通两个仓库并保留上述索引。另在原始 Mind 基线验证建议补丁的适用性、改动范围、回归测试及独立新旧题。补丁、提交、范围或证据改变就重新复核，不补写原回执。
2. 负责人核对候选提交、证据和回退点，单独决定是否允许进入隔离 AstrBot。若批准，亲验真实入口的账号隔离、暂停、重启续接、拒绝过期授权和恢复基线。没有批准就停。
3. 即便隔离验证通过，合并、启用候选和生产部署仍各需负责人决定。演练不会执行这些操作，也不会改变现用版本。
