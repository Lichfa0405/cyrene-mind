# Domain Model — Initial Contract

本文件是概念级模型，不等于最终数据库 Schema。字段调整必须通过 ADR 和测试。

## 1. Subject
代表持续身份主体。区分 Cyrene 主体、用户主体和其他参与者。不得把平台 user_id 直接当成全局主体 ID。

## 2. SourceRef
每条派生记忆都应指向来源：来源系统、来源记录 ID、会话 ID、消息序号/时间范围、内容指纹。来源缺失时降低可信等级，不得伪造出处。

## 3. Event
描述发生过的事情。原始事件不可变；更正通过新事件或 supersede 关系表达。时间字段使用 UTC。

## 4. MemoryRecord
描述可检索的派生记忆，至少区分：
- kind：episodic / semantic / procedural / relational / affective / prospective；
- content：规范化内容；
- source_refs：证据来源；
- confidence：置信度；
- valid_from / valid_to：事实有效时间；
- created_at / updated_at：系统记录时间；
- superseded_by：被新事实替代时的引用。

六类记忆是分类标签，不要求六张表。

## 5. Identity/Profile
区分：
- Core Identity：核心身份与不可由普通循环直接修改的原则；
- Stable Personality：有证据、版本、评估和回滚的人格倾向；
- Dynamic Self State：当前关注、近期状态、情绪与能力评估。

第一版只读读取和生成变更提案，不开放模型直接覆盖 Core Identity。

## 6. Goal/Commitment
目标与承诺需要状态、期限、来源、进展和关闭原因，支持完成、放弃、过期与人工取消。

## 7. 数据真相源待决

现阶段不决定 AstrBot history、event_stream、raw_logs、livingmemory 哪一个独占真相源。先建立 SourceRef 和只读映射报告，拍板后再迁移。
