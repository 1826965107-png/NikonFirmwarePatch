#!/usr/bin/env python3
"""Closed-switch probe for the Z5 II EX-MCU row/column key matrix."""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from wsl_probe_contacts import QMP, QEMU, ROOT


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--profile', default='profiles/z5ii-eg-mcu-001.json')
    p.add_argument('--tag', required=True)
    p.add_argument('--boot-seconds', type=float, default=50)
    p.add_argument('--hold-seconds', type=float, default=1.0)
    p.add_argument('--release-seconds', type=float, default=0.6)
    p.add_argument('--pairs', help='comma-separated row-column pairs; default all 6x5 combinations')
    args = p.parse_args()

    profile = json.loads((ROOT / args.profile).read_text(encoding='utf-8'))
    firmware = (ROOT / profile['firmware']).resolve()
    machine = ','.join([profile['machine'], *profile['properties']])
    out = ROOT / 'work' / ('input-' + args.tag)
    out.mkdir(parents=True, exist_ok=False)
    runtime = Path(tempfile.mkdtemp(prefix='z5ii-matrix-'))
    qmp_path = runtime / 'qmp.sock'
    command = [QEMU, '-M', machine, '-kernel', str(firmware),
               '-accel', 'tcg,thread=single', '-icount', 'shift=0,sleep=on',
               '-smp', profile.get('smp', '4'), '-m', '1024M', '-display', 'none',
               '-serial', 'none', '-monitor', 'none', '-no-reboot',
               '-qmp', f'unix:{qmp_path},server=on,wait=off']
    pairs = args.pairs.split(',') if args.pairs else [
        f'F{row}-F{col}' for row in range(7, 13) for col in range(2, 7)
    ]
    summary = {'tag': args.tag, 'profile': args.profile, 'tests': []}
    with (out / 'stdout.log').open('wb') as stdout, (out / 'stderr.log').open('wb') as stderr:
        proc = subprocess.Popen(command, stdout=stdout, stderr=stderr)
        qmp = None
        try:
            time.sleep(args.boot_seconds)
            if proc.poll() is not None:
                raise RuntimeError(f'QEMU exited early with {proc.returncode}')
            qmp = QMP(qmp_path)
            qmp.command('qmp_capabilities')
            summary['baseline'] = {'switches': qmp.get('native-mcu-switch-state'),
                                   'scanout': qmp.get('engine1548-scanout-state'),
                                   'mcu': qmp.get('native-mcu-state')}
            for pair in pairs:
                before_switches = json.loads(qmp.get('native-mcu-switch-state'))
                before_scanout = json.loads(qmp.get('engine1548-scanout-state'))
                before_mcu = json.loads(qmp.get('native-mcu-state'))
                qmp.set('mcu-pin-shorts', pair)
                time.sleep(args.hold_seconds)
                pressed_switches = json.loads(qmp.get('native-mcu-switch-state'))
                pressed_scanout = json.loads(qmp.get('engine1548-scanout-state'))
                pressed_mcu = json.loads(qmp.get('native-mcu-state'))
                qmp.set('mcu-pin-shorts', '')
                time.sleep(args.release_seconds)
                released_switches = json.loads(qmp.get('native-mcu-switch-state'))
                released_scanout = json.loads(qmp.get('engine1548-scanout-state'))
                released_mcu = json.loads(qmp.get('native-mcu-state'))
                a = bytes.fromhex(before_switches.get('report_hex', ''))
                b = bytes.fromhex(pressed_switches.get('report_hex', ''))
                diff = [{'offset': f'0x{i:02x}', 'before': x, 'pressed': y}
                        for i, (x, y) in enumerate(zip(a, b)) if x != y]
                entry = {
                    'pair': pair, 'diff': diff,
                    'switch_frames': [before_switches.get('frames'), pressed_switches.get('frames'), released_switches.get('frames')],
                    'scanout_frames': [before_scanout.get('frames'), pressed_scanout.get('frames'), released_scanout.get('frames')],
                    'scanout_state': pressed_scanout,
                    'system_resets': [before_mcu.get('system_resets'), pressed_mcu.get('system_resets'), released_mcu.get('system_resets')],
                    'bad_frames': [before_mcu.get('bad_frames'), pressed_mcu.get('bad_frames'), released_mcu.get('bad_frames')],
                }
                summary['tests'].append(entry)
                print(entry['pair'], ','.join(d['offset'] for d in diff) or 'none', flush=True)
                if entry['system_resets'][0] != entry['system_resets'][1] or entry['bad_frames'][0] != entry['bad_frames'][1]:
                    summary['stopped_early'] = entry['pair']
                    break
            summary['final'] = {'switches': qmp.get('native-mcu-switch-state'),
                                'scanout': qmp.get('engine1548-scanout-state'),
                                'mcu': qmp.get('native-mcu-state')}
            qmp.command('quit')
        finally:
            if qmp is not None:
                qmp.close()
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=3)
            shutil.rmtree(runtime, ignore_errors=True)
            (out / 'summary.json').write_text(json.dumps(summary, indent=2), encoding='utf-8')


if __name__ == '__main__':
    main()
