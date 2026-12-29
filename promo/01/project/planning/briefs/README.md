# 首轮交接

从同一版 main 分支开始。先并行制作 [Trae 主工程](trae.md) 和 [WorkBuddy 特效](workbuddy.md)。[Copilot](copilot.md) 可先准备检查脚本，待前两份改动合并到候选分支再验片。负责人决定是否发布。

## 共用接口

主工程从 video/src/effects/MemoryRipple.tsx 具名导入 MemoryRipple。属性类型为 `{ frame: number; seed: number }`，frame 为全片绝对帧 0–449，seed 固定 405。组件返回 1920×1080 透明 SVG，仅绘制星点、光晕与水纹。主工程按底图、特效、聊天框和正文、组合标、角标顺序叠放，角标不归特效控制。

[导演稿](../../storyboards/teaser.md)决定时间，[视觉参数](../../assets/brand/tokens.json)决定位置和颜色。工程识别名 CyreneTeaser。仅使用虚构示例，禁止读取真实聊天、改动业务仓或直接发布。每人回交分支、提交号、复跑命令与未解决问题。
