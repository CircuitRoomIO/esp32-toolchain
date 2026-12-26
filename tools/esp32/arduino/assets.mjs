// SPDX-FileCopyrightText: 2026 CircuitRoom contributors
// SPDX-License-Identifier: GPL-3.0-or-later
import { emulatorAssets } from '../../esp32c3/emulator.mjs';
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { pathToFileURL } from 'node:url';
import { resolve } from 'node:path';

// Keep all build-time inputs, host tools and native test images out of the browser.
export function toolFiles(base, esp = base) {
  const { glue, wasm } = emulatorAssets(esp);
  const files = new Map([
    ['/esp_emu.js', glue], ['/esp_emu_bg.wasm', wasm],
    ['/sdk.bin', readFileSync(resolve(base, 'out/sdk.gz'))],
  ]);
  for (const name of ['compile.worker.mjs', 'image.mjs']) {
    files.set('/' + name, readFileSync(new URL(name, import.meta.url)));
  }
  for (const name of ['cc1plus', 'xtensa-as', 'xtensa-ld']) {
    const loader = readFileSync(resolve(base, 'out', name + '.js'), 'utf8');
    files.set('/' + name + '.js', loader + '\nexport default ' + (name === 'cc1plus' ? 'createModule' : 'Module') + ';\n');
    files.set('/' + name + '.wasm', readFileSync(resolve(base, 'out', name + '.wasm')));
  }
  files.set('/emu.worker.mjs', readFileSync(new URL('emu.worker.mjs', import.meta.url)));
  return files;
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const [, , base, dir, esp = base] = process.argv;
  if (!base || !dir) throw Error('Usage: node assets.mjs BUILD DEST [EMULATOR]');
  const files = toolFiles(base, esp);
  mkdirSync(dir);
  for (const [path, data] of files) writeFileSync(resolve(dir, path.slice(1)), data);
}
