# T-004 — Chat JSONL Schema & Evaluation Set

类型：样本格式审计与测试基准  
建议负责人：Trae  
允许修改：仅 `reports/chat-import/` 与 `tests/fixtures/synthetic/`  
禁止：上传原始聊天全文到第三方；不得修改源文件

## 目标
对脱敏样本确认：
- 每行是否为独立 JSON 对象；
- role、timestamp、conversation/session、message ID 字段；
- tool call / tool result 的表示；
- 多模态附件引用；
- 时区与排序；
- 缺失、重复、编辑、撤回消息处理。

## 输出
- JSON Schema 草案；
- 解析器边界与异常分类；
- 合成测试样本；
- 原文完整性、去重、顺序、来源追溯验收指标。
