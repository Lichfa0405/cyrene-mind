# R2.4-02 · Dot 独立任务 · 只读记忆接口与合成对照

只做本单。向 [Cyrene Mind](https://github.com/Lichfa0405/cyrene-mind) 交付。当前分支仅含任务书，严禁从这里开发。基线 22c6c22e629b8749a9f0d692b48d3ca90fc1a0d9，独立开发分支 agent/dot/r24-02-memory-port。先读 PROJECT_INDEX.md、PROJECT_STATUS.md、AGENT_RULES.md 和 ADR-0003。若分支已存在，先确认是本人任务再继续，禁止覆盖他人提交。

## 边界

allowed_paths 仅 components/demiurge/memory_port/ 和 components/demiurge/tests/test_memory_port*.py。其余路径全部只读。与 [R2.4-01](https://github.com/Lichfa0405/cyrene-mind/pull/17) 并行，不依赖它、不修改 runtime、thinker、Core、宿主、公共接口、根配置或数据库结构。仅 Python 3.12 标准库和既有测试工具。使用临时合成数据，禁止访问真实记忆、生产、密钥、付费模型、外部代理或新增常驻服务。

## 目标

将检索需要的读操作定义为可注入的 Python Protocol 候选。实现现有 SQLite 读取函数的薄适配和无数据库的合成替身，两者通过同一组契约测试。后续由 GPT 在单独的集成分支接入，本单不改调用方。

1. 对照 thinker/memory_access.py 的 query、link_availability，thinker/evidence.py 的 snapshot 及 retrieval.py 的实际调用。逐项说明签名、预算、结果、错误和调用位置。保留原有有序引用、来源、授权范围和时间语义。优先委托原函数，禁止拷贝 SQL 或另写一套授权策略。
2. 构造时绑定受信的 owner、路径与授权范围并隔离可变输入。请求只能缩小授权。证明跨主体、跨项目、越时、未知来源、未授权锚点和伪造范围不会得到越权材料。禁止调用者传路径、SQL、写工具或切换身份。
3. 区分空结果、拒绝、不可用、材料失效。现有实现无法准确区分时记录限制并保守处理，不伪造诊断。无原文错误日志，不自动扩域或切换备用数据源。明确跨调用快照一致性限制。
4. 使用合成正反例覆盖六类来源、首轮与追加、回查可用性、旧 scope、限制条数和字符、敏感过滤、重复引用、无库及异常、并发隔离。真实读取适配与旧函数在相同输入下对照。库前后内容一致，缺失库不得被创建。替身不能承担生产授权。至少演示同一消费函数切换两个实现。
5. 提供 README、离线最小运行命令、方案取舍、接线清单、测试回执、限制及移除方式。运行新增测试、组件全套、ruff check components、git diff --check，列明实际通过、失败与跳过项。

## 远端交付才算完成

推送开发分支至 Lichfa0405/cyrene-mind，核对 git rev-parse HEAD 和 git ls-remote origin refs/heads/agent/dot/r24-02-memory-port 完整 SHA 一致。远端全新检出复跑，向 main 创建标题以 [R2.4-02] 开头的 Draft PR 并附本单链接。回读 PR 编号、链接及 head SHA，回复完整提交、文件范围、命令结果、限制。只保存本地或弹出表单均不得报完成。权限受阻时报告具体步骤并保留补丁，不要转做别的任务。不得自行合并、部署、发 Release 或改任务书。
