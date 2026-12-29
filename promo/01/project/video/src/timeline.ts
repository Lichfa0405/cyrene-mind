// 《星落成涟 · 15 秒导演稿 v1》逐段帧区间。
// 全片单条时间线，绝对帧 0–449，由最外层（CyreneTeaser）统一取帧后传入各场景，
// 不使用 <Sequence> 重定基，保证与特效组件约定的绝对帧一致。

export const WIDTH = 1920;
export const HEIGHT = 1080;
export const FPS = 30;
export const DURATION = 450;

/** 闭区间 [起帧, 止帧]，含首尾，对应导演稿表格行号。 */
export type Range = readonly [number, number];

// 0–17 圆角消息框与第一句淡入
export const QUESTION_IN: Range = [0, 17];
// 18–95 停住读问题（无需动画）
// 96–119 消息框与问题一起淡出
export const QUESTION_OUT: Range = [96, 119];
// 120–143 触水，旧消息淡入（保留引号）
export const REPLY_IN: Range = [120, 143];
// 144–245 让约定被看清（无需动画）
// 246–269 旧消息退场
export const REPLY_OUT: Range = [246, 269];
// 270–299 移除角标（在窗口前段快速淡出，随后视觉焦点交给飞行的光点）
export const LABEL_OUT: Range = [270, 282];
// 270–299 组合标逐渐显现
export const LOCKUP_IN: Range = [270, 299];
// 300–359 让观众读品牌名（水纹由特效负责）
// 360–377 尾句淡入
export const TAGLINE_IN: Range = [360, 377];
// 378–431 静止留读（无需动画）
// 432–449 字标、尾句淡出，449 只留底图
export const CLOSING_OUT: Range = [432, 449];
