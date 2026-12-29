# Copilot · 独立验收

先读[共用接口](README.md)。在 review/teaser 分支只写 review/。可提前准备检查脚本，最终从 Trae 交付的集成提交干净检出。记录系统、字体和 Node 版本。在 video/ 执行 npm ci、npm run render、npm run stills。

用 ffprobe -v error -count_frames -show_streams -show_format ../renders/teaser.mp4 核对 1920×1080、30/1、450 帧、15 秒、H.264、yuv420p、无音轨。两次渲染对比四张 PNG 的像素。分别抽查 119/120、269/270、299/300、359/360、449/0。核对角标、星点衔接、末帧、中文缺字、双字幕与手机缩小可读性。

在 review/ 提交报告。每项写通过、失败或未测，并附证据路径、问题帧和复现命令。没有集成提交时不能判定成片通过。
