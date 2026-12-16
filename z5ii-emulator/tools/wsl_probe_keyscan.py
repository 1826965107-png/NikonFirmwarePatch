#!/usr/bin/env python3
"""Scan Z5 II matrix contacts in one offline boot and watch for display changes."""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from wsl_probe_action import graphics_summary, scanout
from wsl_probe_contacts import QMP, QEMU, ROOT

MATRIX_PAIRS = [
    'F7-F2', 'F7-F4', 'F7-F5', 'F7-F6',
    'F8-F2', 'F8-F4', 'F8-F5', 'F8-F6',
    'F9-F2', 'F9-F4', 'F9-F5', 'F9-F6',
    'F10-F2', 'F10-F4', 'F10-F5', 'F10-F6',
    'F11-F2', 'F11-F3', 'F11-F4', 'F11-F6',
    'F12-F6',
]
EVENT_STATE_ADDRESS = 0x0A0304E22C


def parse_report(qmp):
    state = json.loads(qmp.get('native-mcu-switch-state'))
    return {k: state.get(k) for k in ('frames', 'report_hex')}


def snapshot(qmp):
    result = {
        'graphics': graphics_summary(qmp),
        'scanout': scanout(qmp),
        'switch_report': parse_report(qmp),
    }
    try:
        result['event_words'] = qmp.command('human-monitor-command', {
            'command-line': f'xp /4wx 0x{EVENT_STATE_ADDRESS:x}',
            'cpu-index': 0,
        })['return']
    except Exception as exc:
        result['event_words_error'] = str(exc)
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--profile', default='profiles/z5ii-eg-mcu-001.json')
    parser.add_argument('--tag', required=True)
    parser.add_argument('--pairs', help='comma-separated matrix pairs; default is all 21')
    parser.add_argument('--max-wait', type=float, default=180)
    parser.add_argument('--post-active-ticks', type=int, default=6)
    parser.add_argument('--press-seconds', type=float, default=1.3)
    parser.add_argument('--release-seconds', type=float, default=0.7)
    parser.add_argument('--continue-after-change', action='store_true')
    args = parser.parse_args()

    pairs = [pair.strip() for pair in args.pairs.split(',')] if args.pairs else MATRIX_PAIRS
    if any(not pair for pair in pairs):
        raise SystemExit('empty matrix pair')
    profile = json.loads((ROOT / args.profile).read_text(encoding='utf-8'))
    firmware = (ROOT / profile['firmware']).resolve()
    machine = ','.join([profile['machine'], *profile['properties']])
    out = ROOT / 'work' / ('keyscan-' + args.tag)
    out.mkdir(parents=True, exist_ok=False)
    runtime = Path(tempfile.mkdtemp(prefix='z5ii-keyscan-'))
    qmp_path = runtime / 'qmp.sock'
    command = [
        QEMU, '-M', machine, '-kernel', str(firmware),
        '-accel', 'tcg,thread=single', '-icount', 'shift=0,sleep=on',
        '-smp', profile.get('smp', '4'), '-m', '1024M', '-display', 'none',
        '-serial', 'none', '-monitor', 'none', '-no-reboot',
        '-qmp', f'unix:{qmp_path},server=on,wait=off',
    ]
    summary = {'tag': args.tag, 'profile': args.profile, 'pairs': pairs, 'trials': []}
    with (out / 'stdout.log').open('wb') as stdout, (out / 'stderr.log').open('wb') as stderr:
        process = subprocess.Popen(command, stdout=stdout, stderr=stderr)
        qmp = None
        try:
            time.sleep(40)
            if process.poll() is not None:
                raise RuntimeError(f'QEMU exited early with {process.returncode}')
            qmp = QMP(qmp_path)
            qmp.command('qmp_capabilities')
            started = time.monotonic()
            activation_ticks = None
            while True:
                state = scanout(qmp)
                if state['active'] and state['ticks'] > 0:
                    if activation_ticks is None:
                        activation_ticks = state['ticks']
                    if state['ticks'] - activation_ticks >= args.post_active_ticks:
                        break
                if time.monotonic() - started >= args.max_wait:
                    raise RuntimeError('scanout did not become active before timeout')
                time.sleep(1)
            baseline = snapshot(qmp)
            summary['baseline'] = baseline
            baseline_packets = baseline['graphics']['packets']
            baseline_frames = baseline['scanout']['frames']
            for pair in pairs:
                qmp.set('mcu-pin-shorts', pair)
                time.sleep(args.press_seconds)
                pressed = snapshot(qmp)
                qmp.set('mcu-pin-shorts', '')
                time.sleep(args.release_seconds)
                released = snapshot(qmp)
                delta = {
                    'pressed_packets': pressed['graphics']['packets'] - baseline_packets,
                    'released_packets': released['graphics']['packets'] - baseline_packets,
                    'pressed_frames': pressed['scanout']['frames'] - baseline_frames,
                    'released_frames': released['scanout']['frames'] - baseline_frames,
                    'released_width': released['scanout']['width'],
                    'released_height': released['scanout']['height'],
                }
                trial = {'pair': pair, 'pressed': pressed, 'released': released, 'delta': delta}
                summary['trials'].append(trial)
                print(pair, delta, flush=True)
                display_changed = (
                    delta['pressed_packets'] != 0 or delta['released_packets'] != 0 or
                    delta['pressed_frames'] != 0 or delta['released_frames'] != 0 or
                    delta['released_width'] != baseline['scanout']['width'] or
                    delta['released_height'] != baseline['scanout']['height']
                )
                if display_changed and not args.continue_after_change:
                    summary['first_display_change'] = trial
                    break
            qmp.command('quit')
        finally:
            if qmp is not None:
                qmp.close()
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=3)
            shutil.rmtree(runtime, ignore_errors=True)
            (out / 'summary.json').write_text(json.dumps(summary, indent=2), encoding='utf-8')


if __name__ == '__main__':
    main()
