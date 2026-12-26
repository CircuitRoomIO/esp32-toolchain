# SPDX-FileCopyrightText: 2026 CircuitRoom contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""Build the fixed Arduino runtime and collect the inputs for the browser."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import collections
import gzip
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
os.chdir(sys.argv[1])
ARDUINO = Path('esp32-core-3.3.13')
CORE = ARDUINO / 'cores/esp32'
SDK = Path('esp32-libs')
PREFIX = 'xtensa-esp-elf/bin/xtensa-esp32-elf-'
BUILD = Path('native')
BUILD.mkdir(exist_ok=True)
os.environ.update(SOURCE_DATE_EPOCH='1704067200', LC_ALL='C')


def flags(name):
    return shlex.split((SDK / 'flags' / name).read_text())


def run(*args):
    subprocess.run(args, check=True)


# Keep the fixture's GPIO polling and LEDC on the primary core. ESP-IDF
# still boots both CPUs. The lab does not model concurrent user tasks.
defines = ['-DF_CPU=160000000L', '-DARDUINO_RUNNING_CORE=0', '-DARDUINO=10819', '-DARDUINO_ESP32_DEV',
           '-DARDUINO_ARCH_ESP32', '-DARDUINO_BOARD="ESP32_DEV"', '-DARDUINO_VARIANT="esp32"',
           '-DARDUINO_PARTITION_default', '-DESP32=ESP32', '-DCORE_DEBUG_LEVEL=0',
           '-DARDUINO_USB_CDC_ON_BOOT=0', *flags('defines')]
# Expand the SDK's -iwithprefixbefore pairs explicitly. Passing -iprefix
# also relocates GCC's *own* system header search, so a compiler installed
# in an ancestor directory could silently change the build.
pairs = flags('includes')
if len(pairs) % 2 or set(pairs[::2]) != {'-iwithprefixbefore'}:
    raise ValueError('Unexpected SDK include flags')
includes = ['-I' + str(SDK / 'qio_qspi/include'), '-I' + str(CORE), '-I' + str(ARDUINO / 'variants/esp32')]
for name in pairs[1::2]:
    if Path(name).is_absolute() or '..' in Path(name).parts:
        raise ValueError('Invalid SDK header directory')
    includes.append('-I' + str(SDK / 'include' / name))


def compile_core(source):
    obj = BUILD / (source.name + '.o')
    cpp = source.suffix == '.cpp'
    run(PREFIX + ('g++' if cpp else 'gcc'), *flags('cpp_flags' if cpp else 'c_flags'),
        '-Os', '-g0', *defines, *includes, '-c', source, '-o', obj)
    return obj


sources = sorted(p for p in CORE.rglob('*') if p.suffix in {'.c', '.cpp'})
with ThreadPoolExecutor(6) as pool:
    objects = list(pool.map(compile_core, sources))
run(PREFIX + 'ar', 'rcs', BUILD / 'core.a', *objects)
run(PREFIX + 'g++', *flags('cpp_flags'), '-Os', '-g0', *defines, *includes,
    '-MD', '-MF', BUILD / 'sketch.d', '-x', 'c++', '-c', HERE / 'profile.ino', '-o', BUILD / 'sketch.o')

wrap = ['esp_panic_handler', 'esp_bt_mem_release', 'esp_bt_controller_mem_release']
link = ['-L' + str(SDK / directory) for directory in ('lib', 'ld', 'qio_qspi')]
link += ['-Wl,--wrap=' + fn for fn in wrap] + flags('ld_flags') + flags('ld_scripts')
link += ['-Wl,--start-group', 'native/sketch.o', 'native/core.a', *flags('ld_libs'), '-Wl,--end-group', '-Wl,-EL']
run(PREFIX + 'g++', *link, '-Wl,--Map=native/app.map', '-o', 'native/app.elf')
run(PREFIX + 'size', 'native/app.elf')

# Retain the include search order, including GCC's include_next directories.
probe = subprocess.run([PREFIX + 'g++', *flags('cpp_flags'), *defines, *includes,
                        '-E', '-v', '-x', 'c++', '-'], input='', text=True, capture_output=True, check=True)
search = probe.stderr.split('#include <...> search starts here:\n')[1].split('End of search list.')[0]
root = Path.cwd()
headers = {}
for path in (BUILD / 'sketch.d').read_text().splitlines()[2:]:
    file = Path(path.strip().removesuffix(' \\')).resolve()
    headers['/' + str(file.relative_to(root))] = file.read_bytes()
cpp_args = [*defines, '-nostdinc', '-nostdinc++']
for line in search.splitlines():
    directory = '/' + str(Path(line.strip()).resolve().relative_to(root))
    if any(h.startswith(directory + '/') for h in headers):
        cpp_args += ['-isystem' if directory.startswith('/xtensa-esp-elf/') else '-I', directory]

# Recreate small archives, preserving member order and the names referenced
# by sections.ld. The runtime contains only objects used by this profile.
members = collections.defaultdict(set)
# A library can satisfy references during linking yet contribute no final
# sections. Exclude such libraries (including PHY and the BT controller).
link_map = (BUILD / 'app.map').read_text()
report = link_map.split('Discarded input sections')[0]
live = link_map.split('Linker script and memory map')[1].split('Cross Reference Table')[0]
# Xtensa also emits .xtensa.info, .xt.prop and debug entries for discarded
# objects. Only count data/code allocated in the ESP32 address space.
used = {Path(p) for p in re.findall(
    r'\b0x[345][\da-f]{7}\s+0x[\da-f]+\s+(\S+\.a)\([^()\n]+\)$', live, re.M)}
if not used or any(p.name in ('libbtdm_app.a', 'libphy.a', 'libnet80211.a', 'libpp.a') for p in used):
    raise ValueError('Unexpected libraries in the GPIO profile')
for lib, member in re.findall(r'^(\S+\.a)\((.+?)\)', report, re.M):
    if Path(lib) in used:
        members[Path(lib)].add(member)
if set(members) != used:
    raise ValueError('Unable to match the archives in the linker map')
libs = BUILD / 'libs'
libs.mkdir(exist_ok=True)
objects = {}
for archive, keep in members.items():
    dst = libs / archive.name
    names = subprocess.check_output([PREFIX + 'ar', 't', archive], text=True).splitlines()
    if not keep.issubset(names) or '/lib/' + archive.name in objects:
        raise ValueError(f'Unexpected archive {archive}')
    shutil.copyfile(archive, dst)
    drop = [n for n in names if n not in keep]
    if drop:
        run(PREFIX + 'ar', 'd', dst, *drop)
    run(PREFIX + 'strip', '--strip-debug', dst)
    objects['/lib/' + archive.name] = dst.read_bytes()

scripts = flags('ld_scripts')
for name in scripts[1::2]:
    shutil.copyfile(SDK / 'ld' / name, libs / name)
    objects['/lib/' + name] = (libs / name).read_bytes()
ld_args = ['-m', 'elf32xtensa', '-L/lib', '-EL', '-s', *['--wrap=' + fn for fn in wrap]]
for arg in flags('ld_flags'):
    if arg == '-Wl,--cref':
        continue
    if arg.startswith('-Wl,'):
        ld_args += arg[4:].split(',')
    elif not arg.startswith(('-m', '-f', '-Wno-', '-nostartfiles')):
        ld_args.append(arg)
ld_args += [*scripts, '--start-group', '/sketch.o', '/lib/core.a']
ld_args += list(dict.fromkeys(arg for arg in flags('ld_libs') if '/lib/lib' + arg[2:] + '.a' in objects))
ld_args += ['--end-group', '-o', '/app.elf']
# Confirm that the retained libraries also link with the native ESP linker.
paths = {'-L/lib': '-Lnative/libs', '/sketch.o': 'native/sketch.o',
         '/lib/core.a': 'native/libs/core.a', '/app.elf': 'native/slim.elf'}
run(PREFIX + 'ld', *[paths.get(arg, arg) for arg in ld_args])
run(PREFIX + 'size', 'native/slim.elf')

# Prepare only the first 64 KiB of flash. The browser builds the app at 0x10000.
esptool, = Path.cwd().glob('esptool-*/esptool')
run(esptool, '--chip', 'esp32', 'elf2image', '--flash-mode', 'dio', '--flash-freq', '80m',
    '--flash-size', '4MB', '-o', 'native/boot.bin', SDK / 'bin/bootloader_qio_80m.elf')
run(sys.executable, ARDUINO / 'tools/gen_esp32part.py', '-q',
    ARDUINO / 'tools/partitions/default.csv', 'native/partitions.bin')
run(esptool, '--chip', 'esp32', 'merge-bin', '-o', 'native/base.bin',
    '0x1000', 'native/boot.bin', '0x8000', 'native/partitions.bin',
    '0xe000', ARDUINO / 'tools/partitions/boot_app0.bin')
boot = (BUILD / 'base.bin').read_bytes()
if len(boot) != 65536:
    raise ValueError('Unexpected partition offset')

# Concatenate binary inputs with an index. No sketches or host paths in the package.
data = bytearray()


def pack(files):
    index = []
    for path, contents in files.items():
        index.append([path, len(data), len(contents)])
        data.extend(contents)
    return index


manifest = dict(cpp=cpp_args, ld=ld_args, headers=pack(headers), libraries=pack(objects))
data.extend(boot)
blob = json.dumps(manifest, separators=(',', ':')).encode() + b'\n' + data
Path('out').mkdir(exist_ok=True)
Path('out/sdk.gz').write_bytes(gzip.compress(blob, compresslevel=9, mtime=0))
# Keep provenance separate from the bytes served to the browser.
inventory = {
    'versions': (SDK / 'versions.txt').read_text().splitlines(),
    'headers': sorted(headers),
    'archives': {p.name: sorted(names) for p, names in members.items()},
    'sha256': {name: hashlib.sha256(data).hexdigest()
               for name, data in {**objects, 'boot': boot, 'sdk.gz': Path('out/sdk.gz').read_bytes()}.items()},
}
(BUILD / 'inventory.json').write_text(json.dumps(inventory, indent=2, sort_keys=True) + '\n')
print(len(headers), 'headers,', len(members), 'archives,', len(blob), 'uncompressed bytes')
