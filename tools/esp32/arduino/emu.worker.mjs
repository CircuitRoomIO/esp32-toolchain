// SPDX-FileCopyrightText: 2026 CircuitRoom contributors
// SPDX-License-Identifier: GPL-3.0-or-later
// One ESP32 per worker. The editor sends a firmware image only on first use.
import init, { WasmEmulator } from './esp_emu.js';

const ready = init();
const Z = 3;
let cpu, committed;
let fraction = 0;
let outputs = 0, levels = 0;

self.onmessage = ({ data }) => {
  ready.then(() => advance(data)).catch(error => {
    setTimeout(() => { throw error; });
  });
};

// GPIO_IN and GPIO_IN1 are consecutive. The usable lower-bank pads stop at
// GPIO27. Pack GPIO32 and 33 in bits 28 and 29. GPIO34–39 can never drive.
function bank(bytes) {
  return bytes[0] | bytes[1] << 8 | bytes[2] << 16 | (bytes[3] & 15) << 24 | (bytes[4] & 3) << 28;
}
function outputBit(pin) {
  if (pin >= 34) return 0;
  return 1 << (pin < 32 ? pin : pin - 4);
}

function advance({ image, numbers, gpio, duration, connected }) {
  const width = numbers.length;
  if (image) {
    cpu = new WasmEmulator('esp32');
    cpu.load_default_rom();
    cpu.set_boot_from_rom(true);
    cpu.load_firmware(image);
    committed = new Uint8Array(width).fill(Z);
  }
  if (committed.some((value, slot) => value !== gpio[slot])) {
    return postMessage({ duration: 0, offsets: Uint32Array.of(0), pins: committed });
  }
  for (const [slot, pin] of numbers.entries()) {
    const input = gpio[width + slot] & 3;
    if ((connected & (1 << slot)) && input <= 1 && !(outputs & outputBit(pin)))
      cpu.gpio_set_input(pin, input === 1);
  }

  const offsets = [], pins = [];
  let elapsed = 0;
  while (elapsed < duration) {
    const step = Math.min(duration - elapsed, 1000 - fraction);
    elapsed += step;
    fraction += step;
    if (fraction < 1000) break;
    fraction = 0;
    cpu.run_until(cpu.cycles_per_us());
    if (cpu.faulted()) throw Error('ESP32 fault');
    const state = cpu.gpio_state();
    const enable = (state[2] & 0x0fffffff) | (state[3] & 3) << 28;
    // Sample the matrix pads, including LEDC, instead of just the GPIO latch.
    const high = bank(cpu.read_memory(0x3ff4403c, 8)) & enable;
    const changed = (enable ^ outputs) | (high ^ levels);
    if (!changed) continue;
    outputs = enable;
    levels = high;
    let mask = 0;
    for (const [slot, pin] of numbers.entries()) {
      const bit = outputBit(pin);
      if (!(changed & bit)) continue;
      mask |= 1 << slot;
      committed[slot] = enable & bit ? Number(!!(high & bit)) : Z;
    }
    if (!mask) continue;
    offsets.push(elapsed);
    pins.push(...committed);
    if (mask & connected) break;
    if (offsets.length > 512) return postMessage(null);
  }
  postMessage({ duration: elapsed, offsets: Uint32Array.from(offsets), pins: Uint8Array.from(pins) });
}
