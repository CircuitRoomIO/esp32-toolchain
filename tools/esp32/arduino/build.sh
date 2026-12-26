#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 CircuitRoom contributors
# SPDX-License-Identifier: GPL-3.0-or-later
# Build the independent classic ESP32 browser tools. Use a fresh directory without whitespace.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
avr="$here/../../avr-toolchain"
test "$#" = 2 || { echo "Usage: bash $0 wasm|sdk WORKDIR" >&2; exit 2; }
mkdir -p "$2"
T=$(cd "$2" && pwd)
[[ "$T" != *[[:space:]]* ]] || { echo 'Choose a path without spaces' >&2; exit 2; }
cd "$T"
mkdir -p out
fetch() {
  local name=$1 hash=$2 url=$3
  if [[ ! -f "$name" ]]; then
    curl -fsSL --retry 2 -o "$name.part" "$url"
    echo "$hash  $name.part" | shasum -a 256 -c -
    mv "$name.part" "$name"
  else
    echo "$hash  $name" | shasum -a 256 -c -
  fi
}

wasm() {
  # Reuse the pinned GNU and Emscripten inputs in an offline Xtensa build.
  mkdir -p recipe sources
  # ESP-IDF objects require R_XTENSA_32_ABS and R_XTENSA_PDIFF_ULEB128.
  grep -E '^(gcc|gmp|mpfr|mpc) ' "$avr/sources.lock" > recipe/sources.lock
  echo 'binutils 62fb64eaed80cbcdb0999a3ef7f143a9bac231ee50aaedcfe719b0a3b1637b2b https://codeload.github.com/espressif/binutils-gdb/tar.gz/refs/tags/esp-2.43.0_20261030' >> recipe/sources.lock
  # Espressif crosstool-NG esp-14.4.0_20261030, submodule "overlays".
  echo 'overlay 99ed1b3a8bc8d517f781c10414045ffa1aadc7f83201e324d864a930e9ccbed2 https://codeload.github.com/espressif/xtensa-overlays/tar.gz/ef3bd5ed567e363e714d32402e73f2be99f03cfe' >> recipe/sources.lock
  while read -r name hash url; do
    fetch "sources/$hash" "$hash" "$url"
  done < recipe/sources.lock
  sed 's/--target=avr/--target=xtensa-esp-elf/;s/gcc_options=(/gcc_options=(--disable-multilib /' \
    "$avr/common.sh" > recipe/common.sh
  # Statically select the LX6 instruction set. WASM cannot load a host plugin.
  sed '
    s|^extract gcc binutils gmp mpfr mpc$|& overlay\
cp -R "$src/overlay/xtensa_esp32/gcc/." "$src/gcc/"\
cp -R "$src/overlay/xtensa_esp32/binutils/." "$src/binutils/"|
    s/--enable-ld=default/--enable-ld=default --enable-r-xtensa-32-abs/
    s/avr-as/xtensa-as/g
    s/avr-ld/xtensa-ld/g
    s/sINITIAL_MEMORY=32MB/sINITIAL_MEMORY=64MB/g
    s/sINITIAL_MEMORY=4MB -sSTACK_SIZE=512KB/sINITIAL_MEMORY=16MB -sSTACK_SIZE=2MB/g
    /emit binutils objcopy/d
  ' "$avr/wasm.sh" > recipe/wasm.sh
  grep -q -- '--target=xtensa-esp-elf' recipe/common.sh
  grep -q xtensa_esp32 recipe/wasm.sh
  grep -q -- '--enable-r-xtensa-32-abs' recipe/wasm.sh
  docker build -t circuitroom-esp32-local:emsdk - < "$avr/Dockerfile"
  docker run --rm --network none --security-opt=no-new-privileges --memory=8g \
    --mount "type=bind,src=$T/recipe,dst=/recipe,readonly" \
    --mount "type=bind,src=$T/sources,dst=/inputs,readonly" \
    --mount "type=bind,src=$T/out,dst=/out" \
    circuitroom-esp32-local:emsdk bash /recipe/wasm.sh
}

sdk() {
  local release=https://github.com/espressif
  local cc=$release/crosstool-NG/releases/download/esp-14.4.0_20261030/xtensa-esp-elf-14.4.0_20261030
  local tool=$release/esptool/releases/download/v5.3.1/esptool-v5.3.1
  case "$(uname -s)-$(uname -m)" in
    Darwin-arm64)
      fetch esp-x32.tgz f38d35d05f19b5a46b34cd9e94ad2ac35a800a99ff2afd9d15f1f4c97198dc82 "$cc-aarch64-apple-darwin.tar.gz"
      fetch esptool_py.tgz f63f7203d88cfe4c17aea34d6cf82769458ce204e49a05816c6384c2d299e6ca "$tool-macos-arm64.tar.gz" ;;
    Linux-x86_64)
      fetch esp-x32.tgz d7b9ee77762856423645c17a72d83d6cb143ae3c33ccc921138e9cd4cb69dd8c "$cc-x86_64-linux-gnu.tar.gz"
      fetch esptool_py.tgz e9cc641f8e4a0b644b52836d7a6b59f3c6d3261213c5ccc41f8f3c3035d06aa4 "$tool-linux-amd64.tar.gz" ;;
    *) echo 'Unsupported SDK host' >&2; exit 2 ;;
  esac
  local core=$release/arduino-esp32/releases/download/3.3.13
  fetch core.zip 291aad293e0b3e94a02de0df17f0fbd8c37e79d6c1312c8b33873155f279ba5c "$core/esp32-core-3.3.13.zip"
  fetch esp32-libs.zip 5c560afdcd770345b4714f087d4ec3a3e4a1e7ab0dc078bdab469456974a230e "$core/esp32-libs-3.3.13.zip"
  unzip -qo core.zip
  unzip -qo esp32-libs.zip
  tar -xzf esp-x32.tgz
  tar -xzf esptool_py.tgz
  python3 "$here/prepare.py" "$T"
}

case "$1" in
  wasm) wasm ;;
  sdk) sdk ;;
  *) echo 'Choose wasm or sdk' >&2; exit 2 ;;
esac
