import { build } from 'esbuild';
import { existsSync } from 'node:fs';
import { mkdir, readFile, rm, writeFile } from 'node:fs/promises';

await rm('dist', { recursive: true, force: true });
await mkdir('dist/assets', { recursive: true });

await build({
  entryPoints: ['src/main.tsx'],
  bundle: true,
  minify: true,
  outdir: 'dist/assets',
  entryNames: 'main',
  assetNames: 'main',
  loader: { '.css': 'css' },
  jsx: 'automatic',
  target: ['es2020'],
  define: { 'process.env.NODE_ENV': '"production"' },
  logLevel: 'info',
});

const html = await readFile('index.html', 'utf8');
const style = existsSync('dist/assets/main.css')
  ? '<link rel="stylesheet" href="/assets/main.css" />\n    '
  : '';
const built = html.replace(
  '<script type="module" src="/src/main.tsx"></script>',
  `${style}<script type="module" src="/assets/main.js"></script>`,
);
await writeFile('dist/index.html', built);
console.log('built web/dist');
