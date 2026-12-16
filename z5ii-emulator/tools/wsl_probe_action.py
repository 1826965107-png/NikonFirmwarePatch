#!/usr/bin/env python3
"""Wait for Z5 II scanout to become active, inject one key, and observe follow-up."""
from __future__ import annotations

import argparse
import json
import re
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from wsl_probe_contacts import QMP, QEMU, ROOT


def scanout(qmp):
    return json.loads(qmp.get('engine1548-scanout-state'))


def interrupts(qmp):
    state = scanout(qmp)
    return {'active': state.get('active'), 'ticks': state.get('ticks'),
            'frames': state.get('frames'), 'width': state.get('width'),
            'height': state.get('height'), 'acks': state.get('acks')}


def cpu_pcs(qmp):
    result = {}
    for cpu in range(4):
        text = qmp.command('human-monitor-command', {'command-line': f'info registers {cpu}'})['return']
        match = re.search(r'\bPC=([0-9a-fA-F]+)', text)
        result[str(cpu)] = match.group(1) if match else None
    return result


def graphics_summary(qmp):
    state = json.loads(qmp.get('graphics-state'))
    return {k: state.get(k) for k in ('packets', 'words', 'queued', 'pending', 'fault', 'irq_mask')}


def engine_summary(qmp):
    return {
        'state': json.loads(qmp.get('engine1548-state')),
        'source': json.loads(qmp.get('engine1548-source-state')),
    }


Z5_KEY_STATE = 0x0A033636AC
Z5_KEY_STATE_BYTES = 0x34
Z5_KEY_FLAGS = (0x0A033636A8, 0x0A033636E0, 0x0A033636E4)
Z5_KEY_SNAPSHOT_BASE = 0x0A03363500
Z5_EVENT_DISPATCH_BASE = 0x0A0304E1FC
Z5_EVENT_QUEUE_SLOT = 0x0A033854F8


def key_consumer_memory(qmp):
    qmp.command('stop')
    try:
        translated = qmp.command('human-monitor-command', {
            'command-line': f'gva2gpa 0x{Z5_KEY_SNAPSHOT_BASE:x}', 'cpu-index': 0,
        })['return']
        match = re.search(r'gpa: 0x([0-9a-fA-F]+)', translated)
        if not match:
            raise RuntimeError(f'cannot translate key-state address: {translated!r}')
        physical = int(match.group(1), 16)
        memory = qmp.command('human-monitor-command', {
            'command-line': f'xp /176wx 0x{physical:x}', 'cpu-index': 0,
        })['return']
        callback_flag = qmp.command('human-monitor-command', {
            'command-line': 'xp /1wx 0xa0338545c', 'cpu-index': 0,
        })['return']
        object_pointer_text = qmp.command('human-monitor-command', {
            'command-line': 'xp /1gx 0xa03363508', 'cpu-index': 0,
        })['return']
        pointer_match = re.search(r'0x([0-9a-fA-F]+)', object_pointer_text.split(':', 1)[-1])
        if not pointer_match:
            raise RuntimeError(f'cannot read key callback object pointer: {object_pointer_text!r}')
        object_address = int(pointer_match.group(1), 16)
        object_memory = qmp.command('human-monitor-command', {
            'command-line': f'xp /600wx 0x{object_address:x}', 'cpu-index': 0,
        })['return']
        vtable_pointer_text = qmp.command('human-monitor-command', {
            'command-line': f'xp /1gx 0x{object_address + 0x2b0:x}', 'cpu-index': 0,
        })['return']
        vtable_match = re.search(r'0x([0-9a-fA-F]+)', vtable_pointer_text.split(':', 1)[-1])
        if not vtable_match:
            raise RuntimeError(f'cannot read callback vtable pointer: {vtable_pointer_text!r}')
        vtable_address = int(vtable_match.group(1), 16)
        vtable_memory = qmp.command('human-monitor-command', {
            'command-line': f'xp /32wx 0x{vtable_address:x}', 'cpu-index': 0,
        })['return']
        event_physical_text = qmp.command('human-monitor-command', {
            'command-line': f'gva2gpa 0x{Z5_EVENT_DISPATCH_BASE:x}', 'cpu-index': 0,
        })['return']
        event_match = re.search(r'gpa: 0x([0-9a-fA-F]+)', event_physical_text)
        if not event_match:
            raise RuntimeError(f'cannot translate event dispatcher address: {event_physical_text!r}')
        event_physical = int(event_match.group(1), 16)
        event_memory = qmp.command('human-monitor-command', {
            'command-line': f'xp /16wx 0x{event_physical:x}', 'cpu-index': 0,
        })['return']
        queue_physical_text = qmp.command('human-monitor-command', {
            'command-line': f'gva2gpa 0x{Z5_EVENT_QUEUE_SLOT:x}', 'cpu-index': 0,
        })['return']
        queue_match = re.search(r'gpa: 0x([0-9a-fA-F]+)', queue_physical_text)
        queue_words = ''
        if queue_match:
            queue_physical = int(queue_match.group(1), 16)
            queue_words = qmp.command('human-monitor-command', {
                'command-line': f'xp /4wx 0x{queue_physical:x}', 'cpu-index': 0,
            })['return']
        return {'virtual': f'0x{Z5_KEY_SNAPSHOT_BASE:x}', 'physical': f'0x{physical:x}',
                'words': memory, 'callback_flag': callback_flag,
                'object_physical': f'0x{object_address:x}', 'object_words': object_memory,
                'vtable_physical': f'0x{vtable_address:x}', 'vtable_words': vtable_memory,
                'event_dispatch_physical': f'0x{event_physical:x}',
                'event_dispatch_words': event_memory,
                'event_queue_translation': queue_physical_text, 'event_queue_words': queue_words}
    finally:
        qmp.command('cont')


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--profile', default='profiles/z5ii-eg-mcu-001.json')
    p.add_argument('--tag', required=True)
    p.add_argument('--matrix-pair', help='matrix pair such as F10-F2')
    p.add_argument('--raw-pin', help='raw pin and level such as G1=0')
    p.add_argument('--max-wait', type=float, default=150)
    p.add_argument('--press-seconds', type=float, default=2)
    p.add_argument('--settle-seconds', type=float, default=20)
    p.add_argument('--plugin', action='append', default=[],
                   help='optional QEMU TCG plugin shared object (read-only diagnostic)')
    p.add_argument('--post-active-ticks', type=int, default=0,
                   help='wait for this many additional 33ms scanout ticks before injecting the key')
    args = p.parse_args()
    if bool(args.matrix_pair) == bool(args.raw_pin):
        raise SystemExit('choose exactly one of --matrix-pair or --raw-pin')

    profile = json.loads((ROOT / args.profile).read_text(encoding='utf-8'))
    firmware = (ROOT / profile['firmware']).resolve()
    machine = ','.join([profile['machine'], *profile['properties']])
    out = ROOT / 'work' / ('action-' + args.tag)
    out.mkdir(parents=True, exist_ok=False)
    runtime = Path(tempfile.mkdtemp(prefix='z5ii-action-'))
    qmp_path = runtime / 'qmp.sock'
    command = [QEMU, '-M', machine, '-kernel', str(firmware),
               '-accel', 'tcg,thread=single', '-icount', 'shift=0,sleep=on',
               '-smp', profile.get('smp', '4'), '-m', '1024M', '-display', 'none',
               '-serial', 'none', '-monitor', 'none', '-no-reboot',
               '-qmp', f'unix:{qmp_path},server=on,wait=off']
    for plugin in args.plugin:
        command.extend(['-plugin', f'file={plugin}'])
    if args.plugin:
        command.extend(['-d', 'plugin', '-D', str(out / 'plugin.log')])
    summary = {'tag': args.tag, 'profile': args.profile, 'waits': []}
    with (out / 'stdout.log').open('wb') as stdout, (out / 'stderr.log').open('wb') as stderr:
        proc = subprocess.Popen(command, stdout=stdout, stderr=stderr)
        qmp = None
        try:
            time.sleep(40)
            if proc.poll() is not None:
                raise RuntimeError(f'QEMU exited early with {proc.returncode}')
            qmp = QMP(qmp_path)
            qmp.command('qmp_capabilities')
            started = time.monotonic()
            activation_ticks = None
            while True:
                state = interrupts(qmp)
                summary['waits'].append({'elapsed': round(time.monotonic() - started, 1), **state})
                print('wait', summary['waits'][-1], flush=True)
                if state['active'] and state['ticks'] > 0:
                    if activation_ticks is None:
                        activation_ticks = state['ticks']
                    if state['ticks'] - activation_ticks >= args.post_active_ticks:
                        break
                if time.monotonic() - started >= args.max_wait:
                    raise RuntimeError('scanout did not become active before timeout')
                time.sleep(2)
            summary['before'] = {
                'scanout': scanout(qmp), 'switches': qmp.get('native-mcu-switch-state'),
                'mcu': qmp.get('native-mcu-state'), 'graphics': graphics_summary(qmp),
                'cpus': cpu_pcs(qmp), 'io': qmp.get('native-mcu-io-state'),
                'key_consumer_memory': key_consumer_memory(qmp), 'engine': engine_summary(qmp),
            }
            if args.matrix_pair:
                qmp.set('mcu-pin-shorts', args.matrix_pair)
            else:
                pin, level = args.raw_pin.split('=', 1)
                qmp.set('mcu-pins', f'{pin}={level}')
            time.sleep(args.press_seconds)
            summary['pressed'] = {
                'scanout': scanout(qmp), 'switches': qmp.get('native-mcu-switch-state'),
                'mcu': qmp.get('native-mcu-state'), 'graphics': graphics_summary(qmp),
                'cpus': cpu_pcs(qmp), 'key_consumer_memory': key_consumer_memory(qmp),
                'engine': engine_summary(qmp),
            }
            if args.matrix_pair:
                qmp.set('mcu-pin-shorts', '')
            else:
                pin = args.raw_pin.split('=', 1)[0]
                qmp.set('mcu-pins', f'{pin}=1')
            time.sleep(args.settle_seconds)
            summary['after'] = {
                'scanout': scanout(qmp), 'switches': qmp.get('native-mcu-switch-state'),
                'mcu': qmp.get('native-mcu-state'), 'graphics': graphics_summary(qmp),
                'cpus': cpu_pcs(qmp), 'key_consumer_memory': key_consumer_memory(qmp),
                'engine': engine_summary(qmp),
            }
            print('after', interrupts(qmp), flush=True)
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
