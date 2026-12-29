// 镜 09 v2（1140–1409，38–47 秒）：再查一次（查询返回）。
// v2 重做（f1310、f1510，v1-audit 第 2 条）：
// - 用户主动发 /cyrene_commitments 后才显示「【已确认承诺】」和
//   「1. 周五，一起看星星。 ← 出处 A17#42」，按样张 02 换行。
// - 旁白和字幕统一改为「重启以后，约定还在。」（captions90 已同步），
//   字幕不再复读原话。
// - 重启前（镜 7）可见的出处标记在此展示同一标记 A17#42；
//   用「原消息 · 周一晚」「新会话 · 查询结果」区分两端，保留一条清晰连线。
// - 不先孤立原话、再出现两张同文卡片：查询结果一次性出现。
// 时间与编号是示意数据。
//
// v2 视觉修正（人工审片第 2 条，f1310）：
// - 「新会话 · 查询结果」不再叠住发送气泡：两个端点标签移到窗口内容区
//   顶部同一独立行（左右各一），中间一条清晰虚线连线（BRIEF-v2「保留
//   一条清晰连线」）；发送气泡单独一行在标签行之下。
// - 左上「同一出处 A17#42」不再压窗口标题：删除该重复文字行，改为
//   查询结果卡出处行（← 出处 A17#42）上的一致性高亮光晕——同一标记
//   已由卡片第三行与镜 7 出处注释承载，不再重复一条文字。
// - 「原消息 · 周一晚（示意）」移到顶部左端点，不再压窗口下边框。
// - 垂直分区（窗口 y=185–845，header 96 → 内容区 281 起）：
//   端点标签行基线 336 | 指令气泡 356–503 | 回复卡 515–814（三行
//   lh1.2）| 窗口底 845，回复卡距底 31px；所有文字不碰边框。
// - 角标「流程示意 · 授权私聊」只由全局左上角标承载，窗口 header
//   不再重复（titleRight 删除）。

import React from 'react';
import { Canvas } from '../../components/Canvas';
import { FILM_COLORS, FONT_SIZE, SAMPLE_COLORS } from '../layout90';
import { SANS_STACK } from '../fonts90';
import { FILM_COPY } from '../copy90';
import { fade, prog } from '../lib';
import { ChatWindow, ReplyCard, SendBubble, estimateTextWidth } from '../ui90';

const WIN = { x: 200, y: 185, width: 1520, height: 660 } as const;
const INNER_X = WIN.x + 60;

export const Scene09: React.FC<{ frame: number; range: readonly [number, number] }> = ({
  frame,
  range,
}) => {
  const f = frame - range[0]; // 0–269
  const winOpacity = fade(f, [0, 16], [240, 262]);

  // 用户主动发查询指令：24–44。
  const cmd = prog(f, [24, 44]);
  // 等待半秒：44–74。
  const waiting = f >= 44 && f <= 74;
  // 查询结果（一次性出现，含出处行）：74–98。
  const result = prog(f, [74, 98]);
  // 出处一致性高亮（与镜 7 同一标记，光晕在卡片出处行上）：104–124。
  const sourceHighlight = prog(f, [104, 124]);
  // 两端区分标签：「新会话 · 查询结果」110–130；「原消息 · 周一晚」120–140。
  const newTag = prog(f, [110, 130]);
  const oldTag = prog(f, [120, 140]);
  // 连线（两个端点标签之间的清晰虚线）：130–160。
  const link = prog(f, [130, 160]);

  const cmdText = FILM_COPY.queryCmd;
  const cmdW = Math.ceil(estimateTextWidth(cmdText, FONT_SIZE.message)) + 80;

  // 端点标签行（独立行，基线 336）：左「原消息 · 周一晚（示意）」、
  // 右「新会话 · 查询结果」，中间虚线连线。
  const tagBaseline = 336;
  const oldTagText = '原消息 · 周一晚（示意）';
  const newTagText = FILM_COPY.newSessionTag;
  const oldTagW = Math.ceil(estimateTextWidth(oldTagText, FONT_SIZE.source));
  const newTagW = Math.ceil(estimateTextWidth(newTagText, FONT_SIZE.source));

  // 回复卡第三行（出处行）的基线，用于一致性高亮下划线。
  // ReplyCard 布局：padY=32，行高 = 字号×lh(1.2)；第三行基线：
  //   515 + 32 + 64×1.1 + 72×1.2 + 60×1.1 ≈ 748.6。
  const cardY = 515;
  const glowLineBaseline = cardY + 32 + 64 * 1.1 + 72 * 1.2 + 60 * 1.1;
  const glowW = Math.ceil(estimateTextWidth(FILM_COPY.listLine2, FONT_SIZE.source)) + 48;

  return (
    <Canvas>
      <ChatWindow
        x={WIN.x}
        y={WIN.y}
        width={WIN.width}
        height={WIN.height}
        title="昔涟 / 新会话"
        titleRight={FILM_COPY.sameAccount}
        opacity={winOpacity}
      >
        {/* 两端区分标签：独立行（内容区顶部），不叠气泡、不碰边框 */}
        {oldTag > 0 && (
          <text
            x={INNER_X}
            y={tagBaseline}
            fontFamily={SANS_STACK}
            fontSize={FONT_SIZE.source}
            fill={FILM_COLORS.ice}
            opacity={oldTag * winOpacity * 0.9}
          >
            {oldTagText}
          </text>
        )}
        {newTag > 0 && (
          <text
            x={WIN.x + WIN.width - 60}
            y={tagBaseline}
            textAnchor="end"
            fontFamily={SANS_STACK}
            fontSize={FONT_SIZE.source}
            fill={FILM_COLORS.ice}
            opacity={newTag * winOpacity * 0.9}
          >
            {newTagText}
          </text>
        )}
        {/* 清晰连线：两个端点标签之间（独立于所有文字行的水平虚线） */}
        {link > 0 && (
          <line
            x1={INNER_X + oldTagW + 24}
            y1={tagBaseline - 20}
            x2={INNER_X + oldTagW + 24 + (WIN.width - 120 - oldTagW - newTagW - 96) * link}
            y2={tagBaseline - 20}
            stroke={FILM_COLORS.ice}
            strokeOpacity={0.6}
            strokeWidth={2}
            strokeDasharray="6 8"
          />
        )}

        {/* 查询指令（独立行，标签行之下，右对齐） */}
        {cmd > 0 && (
          <SendBubble
            x={WIN.x + WIN.width - 60 - cmdW}
            y={356}
            width={cmdW}
            text={cmdText}
            opacity={cmd * winOpacity}
          />
        )}

        {/* 等待（气泡之下、卡片之上的空白区，避开右侧气泡） */}
        {waiting && (
          <text
            x={560}
            y={600}
            textAnchor="middle"
            fontFamily={SANS_STACK}
            fontSize={FONT_SIZE.message}
            fill={FILM_COLORS.ice}
            opacity={(0.5 + 0.5 * Math.abs(Math.sin(f / 6))) * winOpacity}
          >
            {FILM_COPY.waiting}
          </text>
        )}

        {/* 查询结果：【已确认承诺】/ 1. 原话 ← 出处（样张 02 换行） */}
        {result > 0 && (
          <ReplyCard
            x={INNER_X}
            y={cardY}
            width={1240}
            lines={[
              { text: FILM_COPY.listTitle, size: 64, color: FILM_COLORS.memory },
              { text: FILM_COPY.listLine1, size: FONT_SIZE.body },
              { text: FILM_COPY.listLine2, size: FONT_SIZE.source, color: SAMPLE_COLORS.subBlue },
            ]}
            opacity={result * winOpacity}
            lineHeight={1.2}
          />
        )}

        {/* 出处一致性高亮：镜 7 同一标记 A17#42 在卡片出处行下方点亮
            （下划线式，不遮文字；替代原「同一出处 A17#42」重复文字行，
            不再压窗口标题）。 */}
        {sourceHighlight > 0 && result > 0.9 && (
          <rect
            x={INNER_X + 60 - 24}
            y={glowLineBaseline + 10}
            width={glowW}
            height={6}
            rx={3}
            fill={FILM_COLORS.memory}
            opacity={sourceHighlight * 0.85 * winOpacity}
          />
        )}
      </ChatWindow>
    </Canvas>
  );
};
