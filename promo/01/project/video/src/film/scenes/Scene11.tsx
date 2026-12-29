// 镜 11 v2（1590–1769，53–59 秒）：权限边界。
// v2 重做（BRIEF-v2 / v1-audit）：
// - 先彻底移除原话、编号、倒影和缩略图（本镜不出现任何约定正文）。
// - 切至另一授权且没有记录的测试账号：显示查询动作和编辑注释「只查自己的记录」
//   （注释是用户自己写的编辑注释，不伪装成机器人回复）。
// - 再进群聊，发送查询，返回「这里不方便谈这类事，私聊找我吧。」
//   （逐字取自 main.py _commit_denied_reply）。
// - 群聊对照标「权限边界示意」。角标「流程示意 · 授权私聊」。

import React from 'react';
import { Canvas } from '../../components/Canvas';
import { FILM_COLORS, FONT_SIZE } from '../layout90';
import { SANS_STACK } from '../fonts90';
import { FILM_COPY } from '../copy90';
import { fade, prog } from '../lib';
import { ChatWindow, ReplyCard, SendBubble, estimateTextWidth } from '../ui90';

export const Scene11: React.FC<{ frame: number; range: readonly [number, number] }> = ({
  frame,
  range,
}) => {
  const f = frame - range[0]; // 0–179

  // 第一视图：另一测试账号（0–90）。
  const accOpacity = fade(f, [0, 18], [78, 92]);
  // 账号内：发送查询动作（14–30），空结果/无记录提示（34–54），
  // 编辑注释「只查自己的记录」（54–74，用户编辑注释样式）。
  const accCmd = prog(f, [14, 30]);
  const accNote = prog(f, [54, 74]);
  const cmdW = Math.ceil(estimateTextWidth(FILM_COPY.queryCmd, FONT_SIZE.message)) + 80;

  // 第二视图：群聊（92–179）。
  const groupOpacity = fade(f, [92, 110], null);
  const groupCmd = prog(f, [100, 116]);
  const refusal = prog(f, [126, 146]);
  const tagOpacity = fade(f, [116, 132], null);

  return (
    <Canvas>
      {/* 视图一：另一授权且没有记录的测试账号 */}
      {accOpacity > 0 && (
        <ChatWindow
          x={280}
          y={220}
          width={1360}
          height={560}
          title={FILM_COPY.otherAccount}
          opacity={accOpacity}
        >
          {accCmd > 0 && (
            <SendBubble
              x={280 + 1360 - 60 - cmdW}
              y={300}
              width={cmdW}
              text={FILM_COPY.queryCmd}
              opacity={accCmd * accOpacity}
            />
          )}
          {/* 查询动作的结果：该账号没有记录（不显示任何约定正文） */}
          {accCmd > 0.8 && (
            <text
              x={960}
              y={520}
              textAnchor="middle"
              fontFamily={SANS_STACK}
              fontSize={FONT_SIZE.message}
              fill={FILM_COLORS.ice}
              opacity={accOpacity * 0.85}
            >
              （该账号没有已确认的承诺）
            </text>
          )}
          {/* 编辑注释：用户自己写的，不是机器人回复 */}
          {accNote > 0 && (
            <g opacity={accNote * accOpacity}>
              <rect
                x={340}
                y={620}
                width={560}
                height={88}
                rx={16}
                fill="none"
                stroke={FILM_COLORS.ice}
                strokeOpacity={0.5}
                strokeWidth={2}
                strokeDasharray="8 6"
              />
              <text
                x={620}
                y={676}
                textAnchor="middle"
                fontFamily={SANS_STACK}
                fontSize={FONT_SIZE.message}
                fill={FILM_COLORS.ice}
              >
                编辑注释：{FILM_COPY.onlyOwnRecords}
              </text>
            </g>
          )}
        </ChatWindow>
      )}

      {/* 视图二：群聊 */}
      {groupOpacity > 0 && (
        <ChatWindow
          x={280}
          y={220}
          width={1360}
          height={560}
          title={FILM_COPY.groupChat}
          opacity={groupOpacity}
        >
          {groupCmd > 0 && (
            <SendBubble
              x={280 + 1360 - 60 - cmdW}
              y={300}
              width={cmdW}
              text={FILM_COPY.queryCmd}
              opacity={groupCmd * groupOpacity}
            />
          )}
          {/* 机器人拒绝回复（逐字） */}
          {refusal > 0 && (
            <ReplyCard
              x={340}
              y={440}
              width={1100}
              lines={[{ text: FILM_COPY.groupRefusal, size: FONT_SIZE.message }]}
              opacity={refusal * groupOpacity}
            />
          )}
        </ChatWindow>
      )}

      {/* 权限边界示意标签 */}
      {tagOpacity > 0 && (
        <text
          x={960}
          y={180}
          textAnchor="middle"
          fontFamily={SANS_STACK}
          fontSize={FONT_SIZE.corner}
          fill={FILM_COLORS.memory}
          opacity={tagOpacity}
        >
          {FILM_COPY.groupTag}
        </text>
      )}
    </Canvas>
  );
};