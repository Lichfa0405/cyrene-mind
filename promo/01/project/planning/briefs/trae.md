# Trae · 15 秒无声主工程

先读[共用接口](README.md)和导演稿。在 feat/teaser-main 分支负责 video/，不改 src/effects/。用 React、TypeScript、Remotion 初始化，提交锁文件。特效尚未到位时，在 scenes/ 内用临时空组件占位。集成时替换为正式导入并删除占位。

复用 sky.svg、lockup.svg。字体固定并等待加载，确保冷启动不跳字。用脚本从仓库同步资产，避免手工复制。按导演稿制作聊天框、文字、品牌转场和尾帧。绝对帧由最外层传入。

在 video/ 支持 npm ci、npm run preview、npm run render、npm run stills。交付根目录 renders/teaser.mp4（H.264、yuv420p、1080p、30fps、450 帧、无音轨）及 renders/60.png、201.png、330.png、408.png。媒体不提交 Git。合入特效后另交候选分支与提交号给 Copilot。
