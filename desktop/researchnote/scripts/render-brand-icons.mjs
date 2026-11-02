import { readFile, writeFile } from 'node:fs/promises';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { Resvg } from '@resvg/resvg-js';

const projectRoot = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const icons = [
  ['icon-192.svg', 'icon-192.png', 192],
  ['icon-512.svg', 'icon-512.png', 512],
  ['icon-maskable-192.svg', 'icon-maskable-192.png', 192],
  ['icon-maskable-512.svg', 'icon-maskable-512.png', 512]
];

for (const [sourceName, targetName, size] of icons) {
  const source = resolve(projectRoot, 'public', 'icons', 'v2', sourceName);
  const target = resolve(projectRoot, 'public', 'icons', 'v2', targetName);
  const svg = await readFile(source);
  const renderer = new Resvg(svg, {
    fitTo: { mode: 'width', value: size },
    background: 'rgba(0,0,0,0)'
  });
  await writeFile(target, renderer.render().asPng());
  process.stdout.write(`Rendered ${targetName} (${size}x${size})\n`);
}
