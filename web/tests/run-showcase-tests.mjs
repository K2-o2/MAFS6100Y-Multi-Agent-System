import { spawnSync } from 'node:child_process';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

import { build } from 'esbuild';

const web = fileURLToPath(new URL('..', import.meta.url));
const out = await mkdtemp(join(tmpdir(), 'mafs-web-showcase-'));

try {
  await build({
    entryPoints: [join(web, 'tests/discoveryPresentation.test.mjs')],
    bundle: true,
    format: 'esm',
    platform: 'node',
    outfile: join(out, 'discoveryPresentation.test.mjs'),
    logLevel: 'silent',
  });
  const result = spawnSync(process.execPath, ['--test', join(out, 'discoveryPresentation.test.mjs')], {
    stdio: 'inherit',
  });
  process.exitCode = result.status ?? 1;
} finally {
  await rm(out, { recursive: true, force: true });
}
