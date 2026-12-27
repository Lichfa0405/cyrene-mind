# R2.4-04 · 记忆读取与后台作业离线接线

Draft，待独立验收。基于 #19 ae6e7d9，未包含 #17、#18 或 #20 的文件。仅组合演练需要这三个分支。普通 Thinker 和原 runtime 命令继续使用原读法。Memory 宿主、Core、正式反思、真实模型和生产配置均未接线。

## 首次复核与改动

原 #19 在组件目录专项 77 项通过。仓库根目录以干净 Python 导入 components.demiurge.memory_port.sqlite_port 会找不到顶层 thinker。根目录 Core 和组件一起收集时 test_memory_port_contract 也依赖先前导入顺序，显式设置 PYTHONPATH=components/demiurge 后 1156 项通过。本分支修复两种包布局，增加独立子进程导入回归。

- memory_port/host.py 只接受宿主显式调用 build_reader，模型和作业请求都没有选库权限。数据库必须存在，拒绝档案本身和同文件别名。路径、设备号、inode 参与作业摘要，档案只存摘要。切换库或切回原读法时旧作业拒绝派发。宿主必须检查返回值和异常，不得自动改走原入口。
- thinker/__init__.py、retrieval.py、wake_evidence.py 共用执行时收窄后的范围。队列子实例继承绑定。旧快照、首轮、链接提示、追加查询和夜间指纹均走同一读法。脱敏扩张导致证据放不下时保留 matched 计数，禁止误开零命中恢复。默认未绑定时不变更旧作业摘要。未修改 Memory 的固定副本，跨仓更新须另审。
- 路径所在目录须可信。身份检查不能防止检查与打开间替换、inode 复用、原文件内容原地变化。每次读有独立事务，跨轮不保证同一快照。没有开放自动写回或反思权限。
- tests/test_port_host.py 新增 11 项。另含原契约测试入口修正及三处端口导入修正。模型与运行时只用于 checks/ports_offline.py 合成验证。

## 独立复跑

在本 PR 的干净根目录，用已安装开发依赖的 Linux Python 3.12 运行。先测本分支，再去临时目录叠加固定依赖，不改分支和工作树。

```bash
set -eo pipefail
python -B -S -c 'from components.demiurge.memory_port import host, demo'
python -B -m pytest -o addopts= -q tests components/demiurge/tests
ruff check components
git fetch origin refs/pull/18/head refs/pull/20/head
tmp=$(mktemp -d)
git archive HEAD | tar -x -C "$tmp"
git archive afd47dcf7830977df936421d82ebc57663d62800 components/demiurge/runtime components/demiurge/tests/test_runtime_process.py | tar -x -C "$tmp"
git archive 553306f0fd6287a33aaaece36f0d1607ba5ab2bc components/demiurge/model_port components/demiurge/tests/test_model_port.py | tar -x -C "$tmp"
cd "$tmp"
python -B -S -m components.demiurge.checks.ports_offline
python -B -O -S -m components.demiurge.checks.ports_offline
python -B -m pytest -o addopts= -q tests components/demiurge/tests
ruff check components
```

## 开发侧证据

组合目录 Core 与组件 1239 项通过，组件 Ruff 通过。普通和优化模式均完成同一演练。父进程提交，独立子进程持有 #17 的 worker 锁并运行调度器，#20 的只读 Reader 查档。指定库原文是 amber，默认库是蓝色。首轮五条无答案，模型替身按摘要回查，第二轮获第六条并引用 event:1。一次尝试、两次模拟请求、合计 70 个模拟 token，重复提交返回同一作业。两库字节不变。其他项目、其他主体、模拟密钥、推理字段和原库路径未进入档案。

模型请求使用 #18 的客户端与标准库 HTTP 解析器，替换连接、禁用 socket.connect，只用内存假凭据。演练复用锁和调度器，未替换常驻 CLI 的默认入口。不能推断实际供应商可用性、费用、长期运行稳定性或生产授权。回退时保持原构建入口，切换前另存档案，核对排队作业，不重放未知结果。
