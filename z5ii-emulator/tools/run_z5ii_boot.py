#!/usr/bin/env python3
"""Run Z5 II EG payload on the Z8 QEMU family and record first missing access."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
WORKSPACE = ROOT.parent
QEMU = os.environ.get('Z5II_QEMU', '/home/z8lab/z8-qemu/.build/build/qemu-system-aarch64')
WSL_DISTRO = os.environ.get('Z5II_WSL_DISTRO', 'Ubuntu-24.04')
DEFAULT_FIRMWARE = ROOT / 'work/z5ii-c120-decrypted/components/eg2270_0120i0.bi'


def to_wsl(path: Path) -> str:
    resolved = path.resolve()
    drive, tail = os.path.splitdrive(str(resolved))
    if not drive:
        return resolved.as_posix()
    return f"/mnt/{drive[0].lower()}{tail.replace(os.sep, '/')}"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--firmware', type=Path, default=DEFAULT_FIRMWARE)
    parser.add_argument('--machine', default='nikon-z8-bringup')
    parser.add_argument('--properties-json', type=Path)
    parser.add_argument('--exclude-property', action='append', default=[])
    parser.add_argument('--properties', action='append', default=[])
    parser.add_argument('--tag', required=True)
    parser.add_argument('--seconds', type=int, default=10)
    parser.add_argument('--ram-mib', type=int, default=1024)
    parser.add_argument('--smp', default='4')
    parser.add_argument('--qemu', default=QEMU, help='WSL path to the patched qemu-system-aarch64 binary')
    parser.add_argument('--wsl-distro', default=WSL_DISTRO)
    args = parser.parse_args()

    if not args.firmware.is_file():
        raise SystemExit(f'firmware not found: {args.firmware}')

    properties = list(args.properties)
    smp = args.smp
    if args.properties_json:
        profile = json.loads(args.properties_json.read_text(encoding='utf-8'))
        excluded = set(args.exclude_property)
        properties.extend(p for p in profile.get('properties', []) if p.split('=', 1)[0] not in excluded)
        smp = profile.get('smp', smp)
    resolved = []
    for item in properties:
        if item.startswith('mcu-image=') and not item.split('=', 1)[1].startswith('/'):
            value = ROOT / item.split('=', 1)[1]
            item = 'mcu-image=' + to_wsl(value)
        resolved.append(item)
    properties = resolved

    machine = args.machine
    if properties:
        machine = ','.join([machine, *properties])

    out = ROOT / 'work' / f'boot-{args.tag}'
    out.mkdir(parents=True, exist_ok=False)

    command = [
        'wsl.exe', '-d', args.wsl_distro, '--exec', 'timeout', f'{args.seconds}s',
        args.qemu, '-M', machine, '-kernel', to_wsl(args.firmware),
        '-accel', 'tcg,thread=single', '-icount', 'shift=0,sleep=on',
        '-smp', smp, '-m', f'{args.ram_mib}M', '-display', 'none',
        '-serial', 'none', '-monitor', 'none', '-no-reboot',
    ]
    completed = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    stdout = completed.stdout.decode('utf-8', 'replace')
    stderr = completed.stderr.decode('utf-8', 'replace')
    (out / 'stdout.log').write_text(stdout, encoding='utf-8')
    (out / 'stderr.log').write_text(stderr, encoding='utf-8')

    unknown = []
    for line in stderr.splitlines():
        match = re.search(r'Z8_UNKNOWN .*', line)
        if match:
            unknown.append(match.group(0))

    result = {
        'tag': args.tag,
        'machine': machine,
        'firmware': to_wsl(args.firmware),
        'firmware_size': args.firmware.stat().st_size,
        'returncode': completed.returncode,
        'unknown_count': len(unknown),
        'first_unknown': unknown[0] if unknown else None,
        'last_unknown': unknown[-1] if unknown else None,
    }
    (out / 'result.json').write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(result, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
