#!/usr/bin/env python3
"""Probe raw Z5 II EX-MCU key contacts while the real MCU firmware runs."""
from __future__ import annotations

import argparse
import json
import shutil
import socket
import subprocess
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
QEMU = '/home/z8lab/z8-qemu/.build/build/qemu-system-aarch64'


class QMP:
    def __init__(self, path: Path):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.connect(str(path))
        self.file = self.sock.makefile('rwb')
        self.greeting = json.loads(self.file.readline())
        self.next_id = 0

    def command(self, execute, arguments=None):
        self.next_id += 1
        request = {'execute': execute, 'id': self.next_id}
        if arguments is not None:
            request['arguments'] = arguments
        self.file.write((json.dumps(request) + '\r\n').encode())
        self.file.flush()
        while True:
            line = self.file.readline()
            if not line:
                raise RuntimeError('QMP connection closed')
            reply = json.loads(line)
            if 'event' in reply:
                continue
            if reply.get('id') == self.next_id:
                if 'error' in reply:
                    raise RuntimeError(str(reply['error']))
                return reply

    def get(self, prop):
        return self.command('qom-get', {'path': '/machine', 'property': prop}).get('return')

    def set(self, prop, value):
        self.command('qom-set', {'path': '/machine', 'property': prop, 'value': value})

    def close(self):
        self.file.close()
        self.sock.close()


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--profile', default='profiles/z5ii-eg-mcu-001.json')
    p.add_argument('--tag', required=True)
    p.add_argument('--boot-seconds', type=float, default=50)
    p.add_argument('--hold-seconds', type=float, default=1.2)
    p.add_argument('--release-seconds', type=float, default=0.8)
    p.add_argument('--address', choices=['22', '23', 'both'], default='both')
    p.add_argument('--bits', default='0-23')
    args = p.parse_args()

    profile = json.loads((ROOT / args.profile).read_text(encoding='utf-8'))
    firmware = (ROOT / profile['firmware']).resolve()
    machine = ','.join([profile['machine'], *profile['properties']])
    out = ROOT / 'work' / ('input-' + args.tag)
    out.mkdir(parents=True, exist_ok=False)
    runtime = Path(tempfile.mkdtemp(prefix='z5ii-input-'))
    qmp_path = runtime / 'qmp.sock'
    command = [QEMU, '-M', machine, '-kernel', str(firmware),
               '-accel', 'tcg,thread=single', '-icount', 'shift=0,sleep=on',
               '-smp', profile.get('smp', '4'), '-m', '1024M', '-display', 'none',
               '-serial', 'none', '-monitor', 'none', '-no-reboot',
               '-qmp', f'unix:{qmp_path},server=on,wait=off']
    first, last = (int(x) for x in args.bits.split('-', 1))
    addresses = ['22', '23'] if args.address == 'both' else [args.address]
    tests = [f'{addr}.{bit}' for addr in addresses for bit in range(first, last + 1)]
    summary = {'tag': args.tag, 'profile': args.profile, 'boot_seconds': args.boot_seconds,
               'hold_seconds': args.hold_seconds, 'tests': []}
    with (out / 'stdout.log').open('wb') as stdout, (out / 'stderr.log').open('wb') as stderr:
        proc = subprocess.Popen(command, stdout=stdout, stderr=stderr)
        qmp = None
        try:
            time.sleep(args.boot_seconds)
            if proc.poll() is not None:
                raise RuntimeError(f'QEMU exited early with {proc.returncode}')
            qmp = QMP(qmp_path)
            qmp.command('qmp_capabilities')
            baseline = {
                'switches': qmp.get('native-mcu-switch-state'),
                'scanout': qmp.get('engine1548-scanout-state'),
                'mcu': qmp.get('native-mcu-state'),
            }
            summary['baseline'] = baseline
            previous_report = json.loads(baseline['switches']).get('report_hex')
            for contact in tests:
                before_switches = json.loads(qmp.get('native-mcu-switch-state'))
                before_scanout = json.loads(qmp.get('engine1548-scanout-state'))
                started = time.monotonic()
                qmp.set('mcu-contacts', contact + '=0')
                time.sleep(args.hold_seconds)
                pressed_switches = json.loads(qmp.get('native-mcu-switch-state'))
                pressed_scanout = json.loads(qmp.get('engine1548-scanout-state'))
                qmp.set('mcu-contacts', contact + '=1')
                time.sleep(args.release_seconds)
                released_switches = json.loads(qmp.get('native-mcu-switch-state'))
                released_scanout = json.loads(qmp.get('engine1548-scanout-state'))
                report = pressed_switches.get('report_hex', '')
                marker = ''
                if report != before_switches.get('report_hex'):
                    marker = 'switch-report-changed'
                if pressed_scanout.get('frames', 0) != before_scanout.get('frames', 0):
                    marker += '+frames'
                if pressed_switches.get('frames', 0) != before_switches.get('frames', 0):
                    marker += '+switches-frames'
                summary['tests'].append({
                    'contact': contact,
                    'elapsed': round(time.monotonic() - started, 3),
                    'marker': marker or 'no-observed-change',
                    'before_report': before_switches.get('report_hex'),
                    'pressed_report': report,
                    'released_report': released_switches.get('report_hex'),
                    'switch_frames': [before_switches.get('frames'), pressed_switches.get('frames'), released_switches.get('frames')],
                    'scanout_frames': [before_scanout.get('frames'), pressed_scanout.get('frames'), released_scanout.get('frames')],
                    'scanout_active': pressed_scanout.get('active'),
                    'scanout_size': [pressed_scanout.get('width'), pressed_scanout.get('height')],
                })
                print(contact, summary['tests'][-1]['marker'], flush=True)
                previous_report = report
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
