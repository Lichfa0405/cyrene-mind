# Module Boundaries

## 1. Core 允许知道什么

Core 可以知道：
- Subject / Session / Event / Memory / Identity / Goal 等领域概念；
- Provider 与 Repository 的抽象接口；
- UTC 时间、来源引用、置信度、版本和策略结果。

Core 不可以知道：
- AstrBot 的 Star、Context、filter、Req 等类型；
- DSH、Copilot、Trae、WorkBuddy 的 SDK；
- QQ、微信、Discord 等平台原生对象；
- 某个模型供应商的专有请求结构。

## 2. 三层边界

| 层 | 职责 | 禁止 |
|---|---|---|
| Domain/Data | 不变量、数据模型、来源证据 | I/O、LLM、宿主 SDK |
| Application/Decision | 用例编排、召回、上下文、策略 | 直接依赖具体数据库/宿主 |
| Adapters/Integration | SQLite、AstrBot、HTTP、Provider 适配 | 自行实现人格/记忆业务规则 |

## 3. 依赖方向

Adapters → Application → Domain。  
Domain 不反向依赖 Application 或 Adapters。  
Provider 与 Repository 通过 Protocol/Port 注入。

## 4. 现有系统迁移

旧插件先作为 Legacy Adapter/Repository 保留。通过 Facade 将现有能力暴露给新 Core；逐项 shadow compare；验收后才切换单项能力。任何阶段都应可回退到旧实现。
