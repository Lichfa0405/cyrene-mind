# R2.4-04 增量回归 · 开发侧待验收

基于 #21 33adda3932a4c3a75e1c4a5f79476a2f633afd9f，包含 #19 ae6e7d9。新增本说明和 tests/test_port_drift.py。只复用合成夹具，未改运行逻辑。退出候选可直接切回 #21。

在临时目录按 [原组合说明](README.md) 复跑。Linux Python 3.12.16，以下为开发侧记录，未代替独立验收。

```bash
export PYTEST_DISABLE_PLUGIN_AUTOLOAD=1
python -B -m pytest -q -o addopts= components/demiurge/tests/test_port_drift.py
python -B -m pytest -q -o addopts= tests components/demiurge/tests
ruff check components
```

原 #21 单支 1167 passed，按说明叠加 #20 和 #18 后 1239 passed。普通与优化模式分别演练一次，均为一次尝试、两次替身请求、引用 event:1。新增专项 12 passed，单支连新增用例 1179 passed，组件检查通过。

| 合成场景 | 观察结果 |
|---|---|
| 项目授权删除一项、缩小时间、撤销链接、旧范围变化、排队后同路径换库 | 旧指纹拒绝，作业失败，替身调用为零 |
| 首次请求后换库，随后按摘要查原文 | 仅首轮调用，未混入替换库内容或产生引用 |
| 模型最终引用其他项目 | 两轮后拒绝，最终引用和来源为空 |
| 正常回查 | 首轮可见证据摘要与预扫一致，第二轮得到原文，引用与来源均为 event:1 |
| 模拟重启和租约过期 | 有派发标记转 review，无标记转 interrupted，均未自动重派 |
| 新旧范围各四次虚拟夜间检查 | 首次执行、未变跳过、可见材料改变再执行、换库报告 evidence_error。落盘摘要与模型所见一致 |

独立复核建议另造一份合成材料，交换项目与主体、改变不可见材料、在首次读后移走文件，核对派发次数、最终来源顺序与恢复状态。只在临时目录操作。测试没有证明检查与打开之间的原子性、跨轮一致快照、生产授权或真实模型行为。未部署、未启用计划或自动写回。
