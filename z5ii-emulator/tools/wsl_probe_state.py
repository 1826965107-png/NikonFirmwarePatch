#!/usr/bin/env python3
"""Run Z5 II on the WSL QEMU build, pause before timeout, and capture state."""
from __future__ import annotations

import argparse
import json
import re
import shutil
import socket
import subprocess
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
QEMU = '/home/z8lab/z8-qemu/.build/build/qemu-system-aarch64'
QOM_PROPERTIES = [
    'graphics-state', 'serial-state', 'adc-state', 'task1500-control-state',
    'engine1548-state', 'engine1548-source-state', 'engine1548-scanout-state',
    'raw-pipeline-state', 'runtime-clock-state',
        'native-mcu-state', 'native-mcu-io-state', 'native-mcu-panel-state',
    'imu-state', 'eye-gpio-state',
]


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

    def close(self):
        self.file.close()
        self.sock.close()


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--profile', default='profiles/z5ii-eg-boot-progress.json')
    p.add_argument('--tag', required=True)
    p.add_argument('--seconds', type=int, default=15)
    p.add_argument('--plugin', action='append', default=[],
                   help='optional QEMU TCG plugin argument string')
    args = p.parse_args()

    profile = json.loads((ROOT / args.profile).read_text(encoding='utf-8'))
    firmware = (ROOT / profile['firmware']).resolve()
    machine = ','.join([profile['machine'], *profile['properties']])
    out = ROOT / 'work' / ('state-' + args.tag)
    out.mkdir(parents=True, exist_ok=False)
    runtime = Path(tempfile.mkdtemp(prefix='z5ii-state-'))
    qmp_path = runtime / 'qmp.sock'
    command = [
        QEMU, '-M', machine, '-kernel', str(firmware),
        '-accel', 'tcg,thread=single', '-icount', 'shift=0,sleep=on',
        '-smp', profile.get('smp', '4'), '-m', '1024M', '-display', 'none', '-serial', 'none',
        '-monitor', 'none', '-no-reboot',
        '-qmp', f'unix:{qmp_path},server=on,wait=off',
    ]
    for plugin in args.plugin:
        command.extend(['-plugin', f'file={plugin}'])
    if args.plugin:
        command.extend(['-d', 'plugin', '-D', str(out / 'plugin.log')])
    with (out / 'stdout.log').open('wb') as stdout, (out / 'stderr.log').open('wb') as stderr:
        proc = subprocess.Popen(command, stdout=stdout, stderr=stderr)
        qmp = None
        try:
            time.sleep(args.seconds)
            if proc.poll() is not None:
                raise RuntimeError(f'QEMU exited early with {proc.returncode}')
            qmp = QMP(qmp_path)
            qmp.command('qmp_capabilities')
            qmp.command('stop')
            result = {
                'profile': profile,
                'qemu_sha256': profile['qemu_sha256'],
                'seconds': args.seconds,
                'status': qmp.command('query-status')['return'],
                'cpus': {},
                'qom': {},
            }
            for cpu in range(4):
                reply = qmp.command('human-monitor-command', {'command-line': f'info registers {cpu}'})
                text = reply['return']
                pc = re.search(r'\bPC=([0-9a-fA-F]+)', text)
                result['cpus'][str(cpu)] = {
                    'pc': pc.group(1) if pc else None,
                    'text': text,
                }
            for prop in QOM_PROPERTIES:
                try:
                    reply = qmp.command('qom-get', {'path': '/machine', 'property': prop})
                    result['qom'][prop] = reply.get('return')
                except Exception as exc:
                    result['qom'][prop] = {'error': str(exc)}
            result['memory_dumps'] = {}
            for label, address, words in [
                ('serial7-tx', 0xa03cebf80, 38),
                ('serial7-rx', 0xa03ce8b00, 38),
                ('runtime-a02bcb000', 0xa02bcb000, 64),
                ('runtime-a02bcb100', 0xa02bcb100, 64),
                ('runtime-a02bcb200', 0xa02bcb200, 16),
                ('stack-a02805180', 0xa02805180, 16),
                ('helper-082013c0', 0x082013c0, 16),
            ]:
                reply = qmp.command('human-monitor-command', {
                    'command-line': f'xp /{words}wx 0x{address:x}'
                })
                result['memory_dumps'][label] = reply['return']
            (out / 'state.json').write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
            print(json.dumps({
                'status': result['status'],
                'cpus': {k: v['pc'] for k, v in result['cpus'].items()},
                'qom_errors': {k: v for k, v in result['qom'].items() if isinstance(v, dict) and 'error' in v},
            }, indent=2))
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


if __name__ == '__main__':
    main()
