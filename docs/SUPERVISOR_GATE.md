# 监督任务审核卡与回退演练

**真实候选只出审核卡，不产生批准。** 演练用的是临时创建的纯文本 Git 提交，不能把演练结果当成对候选、合并、部署或接入 AstrBot 的授权。原有[召回审核包](REVIEW_PACK.md)和旧候选的暂缓结论不变。

## 本次实际状态

工单 `cyrene-supervised-scorer-01` 第 1 版的[执行回执](../eval/supervised_execution/receipt.json)为 `failed`，候选提交为空，测试列表为空；[独立证据](../eval/supervised_execution/evidence.json)也明确标记为未执行。**结论为 HOLD，不进入真实试用。** 这条失败记录不能用后来的合成结果覆盖。

静态复核已对上原工单、建议补丁和检查日志的 SHA-256。按下述规则独立复算，这份失败归档对应的预期卡片指纹是 `8cbab37e00239fe8b71a578daf232447c95e45eaf90fdb7a6a199bd419930be6`。这是对原始材料的交叉检查，不是运行回执。初次交付时云端计算机未能启动，以下命令尚未运行。

## 复核入口

在仓库根目录，使用 Python 3.12 和本机 Git，均无需联网：

```sh
python -B -m eval.supervisor_gate --demo
python -B -m unittest discover -s tests -p 'test_supervisor_gate.py' -v
```

第一条命令只接受内置样例。退出 0 才表示当次演练通过，输出包含 `fixture: true`、`authorized: false`、`active_trial: false`；退出 1 表示复核失败，退出 2 表示参数错误。不能传仓库、目录、候选、脚本、用户身份或批准文件。测试失败或未运行时均不作通过结论。

## 审核卡约束

由集成层先核对原始归档、执行者和独立复核者，再用实际证据重新生成 `review`，不得沿用先前的结论：

```python
from eval.supervisor_gate import pending_gate
from eval.supervisor_reviewer import make_review

review = make_review(receipt, evidence)
card = pending_gate(task, receipt, review)
```

- 校验工单版本、基线、文件范围、回执与独立复核的摘要链。卡片列出基线、候选、允许和实际修改的文件、测试名与退出码、补丁和日志摘要、执行回执摘要、独立复核者、复核与证据摘要，回退点固定为基线。
- 负向结果 `hold` / `no_go` 可留档。即使结论为 `approval_pending`，`ok` 也只表示卡片与输入自洽；`actor` 和 `target` 仍为空，`authorized`、`applied`、`release_ready` 均为假。
- 演练决定仅允许 `fixture-` 工单、非人工导入的测试回执、独立复核合格及唯一目标 `fixture:scratch`。决定的 SHA-256 覆盖完整工单、执行回执、独立复核、决定人、批准或拒绝、失效时间、目标和回退点。JSON 用 UTF-8、键排序、无额外空格、保留中文、禁止非有限数。时间为 Unix 整数秒，到期即失效。
- 验证决定格式不等于允许试用：明确拒绝本身是有效记录，但必须停止。缺失、超时、候选或复核证据改变、范围扩张、目标漂移也必须停止。旧批准不随新提交迁移。历史决定不代表当前仍有效。
- 摘要不是签名。这里不验证出具者在现实中的身份，不查远端最新版本，也不证明有人实际批准。不能通过重算摘要来补办授权。

## 怎样看演练结果

1. 在独立临时目录内建无远端的裸仓库，只写两个固定文本版本。读取明确的完整提交和固定文件，不读取分支工作树，不执行候选程序。
2. `checks` 显示反例是否被挡住。拒绝样例用独立工单，拒绝后不再发起试用。修改候选、范围或证据时，即便重算下层回执之间的引用，原决定也应失效。`unapproved_revision` 是另一个内容完全相同、提交号不同的真实临时提交，不能出现在试用记录里。
3. `events` 顺序必须是 `baseline → trial → paused → rolled_back`。试用和暂停对应同一候选；暂停时撤掉活动文件；恢复时从原基线对象重新读取，不能依赖批准继续有效。
4. 新启动的隔离 Python 进程重新打开文件，核对已恢复的内容摘要、暂停文件不存在及完整有序审计记录的摘要。记录按上条事件摘要串联；`restored_revision` 必须等于基线。临时目录随后清理。
5. 这是**离线进程重开**与文件替换演练，不是宿主重启或生产故障恢复，也没有运行真实候选。若将来另获授权，仍需重新核对具体候选、测试实例、数据边界、回退点和实际批准，并在独立实例上另做端到端验证。停止这个演练不会改变现有策略或仓库分支。
