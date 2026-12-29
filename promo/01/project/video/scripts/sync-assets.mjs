// 从仓库 assets/brand 同步资产到 video/public/brand，避免手工复制。
// 在 preview / render / stills 前自动执行。
import { copyFileSync, mkdirSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
// here = video/scripts；上溯两级即仓库根（video/scripts -> video -> 仓库根）。
const repoRoot = resolve(here, '..', '..');
const sourceDir = join(repoRoot, 'assets', 'brand');
const targetDir = resolve(here, '..', 'public', 'brand');

mkdirSync(targetDir, { recursive: true });

const files = ['sky.svg', 'lockup.svg', 'mark.svg'];

for (const file of files) {
  copyFileSync(join(sourceDir, file), join(targetDir, file));
  console.log(`synced assets/brand/${file} -> public/brand/${file}`);
}
