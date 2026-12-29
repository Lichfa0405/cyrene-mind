import React from 'react';
import { Composition } from 'remotion';
import { CyreneTeaser } from './CyreneTeaser';
import { DURATION, FPS, HEIGHT, WIDTH } from './timeline';
import { CyreneFilm90 } from './film/CyreneFilm90';
import { FILM_DURATION, FILM_FPS, FILM_HEIGHT, FILM_WIDTH } from './film/timeline90';

/** review 版：烧录字幕。clean 版：关闭字幕，保留界面/品牌/状态标签/网址。 */
const Film90Review: React.FC = () => <CyreneFilm90 showCaptions />;
const Film90Clean: React.FC = () => <CyreneFilm90 showCaptions={false} />;

export const RemotionRoot: React.FC = () => {
  return (
    <>
      <Composition
        id="CyreneTeaser"
        component={CyreneTeaser}
        durationInFrames={DURATION}
        fps={FPS}
        width={WIDTH}
        height={HEIGHT}
      />
      <Composition
        id="CyreneFilm90Review"
        component={Film90Review}
        durationInFrames={FILM_DURATION}
        fps={FILM_FPS}
        width={FILM_WIDTH}
        height={FILM_HEIGHT}
      />
      <Composition
        id="CyreneFilm90Clean"
        component={Film90Clean}
        durationInFrames={FILM_DURATION}
        fps={FILM_FPS}
        width={FILM_WIDTH}
        height={FILM_HEIGHT}
      />
      {/* 低清粗剪：640×360，用于无声叙事自检，不交付。 */}
      <Composition
        id="CyreneFilm90Rough"
        component={Film90Review}
        durationInFrames={FILM_DURATION}
        fps={FILM_FPS}
        width={640}
        height={360}
      />
    </>
  );
};