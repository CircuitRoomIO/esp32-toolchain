// SPDX-FileCopyrightText: 2026 CircuitRoom contributors
// SPDX-License-Identifier: GPL-3.0-or-later
// One compilation per worker. Only the source text comes from the editor.
import { flashImage } from './image.mjs';

async function fetchBytes(path) {
  const response = await fetch(path, { mode: 'same-origin', redirect: 'error' });
  if (!response.ok) throw Error('Could not load ' + path);
  return new Uint8Array(await response.arrayBuffer());
}

let stage = 'compile';
const memoryBytes = {};
async function run(name, args, files, output) {
  stage = { cc1plus: 'compile', 'xtensa-as': 'assemble', 'xtensa-ld': 'link' }[name];
  const [{ default: create }, wasmBinary] = await Promise.all([
    import('./' + name + '.js'), fetchBytes(name + '.wasm'),
  ]);
  const log = [];
  const module = await WebAssembly.compile(wasmBinary);
  let memory;
  const tool = await create({
    noInitialRun: true,
    instantiateWasm(imports, receive) {
      const instance = new WebAssembly.Instance(module, imports);
      memory = Object.values(instance.exports).find(value => value instanceof WebAssembly.Memory);
      receive(instance, module);
    },
    printErr(line) { if (log.length < 50 && !log.includes(line)) log.push(line.slice(0, 1000)); },
  });
  for (const [path, data] of files) {
    tool.FS.mkdirTree(path.substring(0, path.lastIndexOf('/')) || '/');
    tool.FS.writeFile(path, data);
  }
  const status = tool.callMain(args);
  if (status || !tool.FS.analyzePath(output).exists) throw Error(log.join('\n') || name + ' failed');
  memoryBytes[name] = memory.buffer.byteLength;
  return tool.FS.readFile(output);
}

async function compile(source) {
  if (typeof source !== 'string' || source.includes('\0') || new TextEncoder().encode(source).length > 16384)
    throw Error('Expected up to 16 KiB of source without NUL characters.');
  const stream = new Blob([await fetchBytes('sdk.bin')]).stream().pipeThrough(new DecompressionStream('gzip'));
  const bytes = new Uint8Array(await new Response(stream).arrayBuffer());
  const end = bytes.indexOf(10);
  const sdk = JSON.parse(new TextDecoder().decode(bytes.subarray(0, end)));
  const unpack = entries => entries.map(([path, start, size]) =>
    [path, bytes.subarray(end + 1 + start, end + 1 + start + size)]);
  if (sdk.ld[0] !== '-m' || sdk.ld[1] !== 'elf32xtensa') throw Error('Expected the ESP32 Xtensa SDK.');
  const cpp = '#include <Arduino.h>\n#line 1 "sketch.ino"\n' + source;
  const asm = await run('cc1plus', [
    '-quiet', '-mlongcalls', '-mabi=windowed', '-fno-builtin-memcpy', '-fno-builtin-memset',
    '-fno-builtin-bzero', ...sdk.cpp, '-std=gnu++20', '-Os', '-fno-rtti', '-fexceptions',
    '-ffunction-sections', '-fdata-sections', '-fstrict-volatile-bitfields', '-fno-jump-tables',
    '-fno-tree-switch-conversion', '-fstack-protector', '-fmax-errors=4', '-fdiagnostics-color=never',
    '/sketch.cpp', '-o', '/sketch.s',
  ], [...unpack(sdk.headers), ['/sketch.cpp', cpp]], '/sketch.s');
  const obj = await run('xtensa-as', ['--longcalls', '-o', '/sketch.o', '/sketch.s'],
    [['/sketch.s', asm]], '/sketch.o');
  const elf = await run('xtensa-ld', sdk.ld,
    [...unpack(sdk.libraries), ['/sketch.o', obj]], '/app.elf');
  stage = 'image';
  return flashImage(elf, bytes.subarray(-65536));
}

self.onmessage = async ({ data }) => {
  self.onmessage = null;
  try {
    const start = performance.now();
    const image = await compile(data);
    postMessage({ image, memoryBytes, ms: performance.now() - start }, [image.buffer]);
  } catch (error) {
    postMessage({ stage, error: error.message || String(error) });
  }
};
