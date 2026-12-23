"""Measure a fixed Quest-to-host clock offset over an existing ADB connection."""
import argparse
import json
from pathlib import Path
import subprocess
import time


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--adb', default='adb')
    parser.add_argument('--serial', required=True)
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    samples = []
    for _ in range(7):
        before = time.time()
        output = subprocess.check_output([args.adb, '-s', args.serial, 'shell', 'date', '+%s%N'],
                                         text=True, timeout=5)
        after = time.time()
        samples.append(dict(rtt_s=after-before, offset_s=(before+after)/2-int(output.strip())/1e9))
    selected = min(samples, key=lambda s: s['rtt_s'])
    if not 0 <= selected['rtt_s'] <= 0.05:
        raise SystemExit('ADB round trip exceeds 50 ms; use USB for clock calibration')
    data = dict(method='ADB device date, host midpoint, minimum RTT', serial=args.serial,
                host_time=time.time(), samples=samples, selected=selected)
    Path(args.output).write_text(json.dumps(data, indent=2))
    print(f"Clock offset {selected['offset_s']:+.6f} s; RTT {selected['rtt_s']*1000:.1f} ms")


if __name__ == '__main__':
    main()
