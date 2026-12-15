#!/usr/bin/env python3
"""Probe Z5 II EX-MCU raw GPIO inputs and record any key-report reaction."""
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
    p.add_argument('--pins', help='comma-separated pins to probe; default scans all input pins')
    args = p.parse_args()

    profile = json.loads((ROOT / args.profile).read_text(encoding='utf-8'))
    firmware = (ROOT / profile['firmware']).resolve()
    machine = ','.join([profile['machine'], *profile['properties']])
    out = ROOT / 'work' / ('input-' + args.tag)
    out.mkdir(parents=True, exist_ok=False)
    runtime = Path(tempfile.mkdtemp(prefix='z5ii-gpio-'))
    qmp_path = runtime / 'qmp.sock'
    command = [QEMU, '-M', machine, '-kernel', str(firmware),
               '-accel', 'tcg,thread=single', '-icount', 'shift=0,sleep=on',
               '-smp', profile.get('smp', '4'), '-m', '1024M', '-display', 'none',
               '-serial', 'none', '-monitor', 'none', '-no-reboot',
               '-qmp', f'unix:{qmp_path},server=on,wait=off']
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
            io0 = json.loads(qmp.get('native-mcu-io-state'))
            baseline = {'switches': qmp.get('native-mcu-switch-state'),
                        'scanout': qmp.get('engine1548-scanout-state'),
                        'mcu': qmp.get('native-mcu-state')}
            summary['baseline'] = baseline
            candidates = []
            skipped = ['C0', 'C14', 'C15', 'G7']
            for g in io0['gpio'][:7]:
                port = chr(65 + g['port'])
                for pin in range(16):
                    name = f'{port}{pin}'
                    if ((g['mode'] >> (2 * pin)) & 3) == 0 and name not in skipped:
                        candidates.append((name, (g['input'] >> pin) & 1))
            if args.pins:
                pin_levels = {}
                for g in io0['gpio'][:7]:
                    port = chr(65 + g['port'])
                    for pin in range(16):
                        pin_levels[f'{port}{pin}'] = (g['input'] >> pin) & 1
                candidates = [(name, pin_levels[name]) for name in args.pins.split(',')]
            summary['skipped'] = skipped
            for name, original in candidates:
                before_switches = json.loads(qmp.get('native-mcu-switch-state'))
                before_scanout = json.loads(qmp.get('engine1548-scanout-state'))
                before_mcu = json.loads(qmp.get('native-mcu-state'))
                changed_level = 1 - original
                started = time.monotonic()
                qmp.set('mcu-pins', f'{name}={changed_level}')
                time.sleep(args.hold_seconds)
                pressed_switches = json.loads(qmp.get('native-mcu-switch-state'))
                pressed_scanout = json.loads(qmp.get('engine1548-scanout-state'))
                pressed_mcu = json.loads(qmp.get('native-mcu-state'))
                qmp.set('mcu-pins', f'{name}={original}')
                time.sleep(args.release_seconds)
                released_switches = json.loads(qmp.get('native-mcu-switch-state'))
                released_scanout = json.loads(qmp.get('engine1548-scanout-state'))
                released_mcu = json.loads(qmp.get('native-mcu-state'))
                report = pressed_switches.get('report_hex', '')
                markers = []
                if report != before_switches.get('report_hex'):
                    markers.append('switch-report-changed')
                if pressed_switches.get('frames', 0) != before_switches.get('frames', 0):
                    markers.append('switch-frames')
                if pressed_scanout.get('frames', 0) != before_scanout.get('frames', 0):
                    markers.append('scanout-frames')
                if pressed_mcu.get('system_resets') != before_mcu.get('system_resets'):
                    markers.append('mcu-reset')
                if pressed_mcu.get('bad_frames') != before_mcu.get('bad_frames'):
                    markers.append('bad-frames')
                entry = {
                    'pin': name, 'original_level': original, 'probe_level': changed_level,
                    'elapsed': round(time.monotonic() - started, 3),
                    'marker': '+'.join(markers) or 'no-observed-change',
                    'before_report': before_switches.get('report_hex'),
                    'pressed_report': report,
                    'released_report': released_switches.get('report_hex'),
                    'switch_frames': [before_switches.get('frames'), pressed_switches.get('frames'), released_switches.get('frames')],
                    'scanout_frames': [before_scanout.get('frames'), pressed_scanout.get('frames'), released_scanout.get('frames')],
                    'system_resets': [before_mcu.get('system_resets'), pressed_mcu.get('system_resets'), released_mcu.get('system_resets')],
                    'bad_frames': [before_mcu.get('bad_frames'), pressed_mcu.get('bad_frames'), released_mcu.get('bad_frames')],
                }
                summary['tests'].append(entry)
                print(name, entry['marker'], flush=True)
                if 'mcu-reset' in markers or 'bad-frames' in markers:
                    summary['stopped_early'] = name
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
