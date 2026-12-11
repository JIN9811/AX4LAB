#!/usr/bin/env python3
"""Standalone equipment registration through Virtual Lab; never moves an arm.

Keep scanning separate from specimen transfer and scale weighing. The existing
registration API retains revision checks, evidence and per-target fit results.
"""
import argparse
import json
import time
import urllib.request


def request(base, path, body=None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(base.rstrip('/') + path, data=data,
                                 headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=15) as response:
        return json.load(response)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--target', choices=['scale', 'printer_left', 'printer_right'], required=True)
    parser.add_argument('--url', default='http://127.0.0.1:8795')
    parser.add_argument('--wait', action='store_true')
    args = parser.parse_args()
    current = request(args.url, '/api/layout')
    job = request(args.url, '/api/position-update', {'targets': [args.target], 'etag': current['etag']})['job']
    print(json.dumps(job, ensure_ascii=False), flush=True)
    terminal = {'succeeded', 'partial', 'rejected', 'error', 'conflict', 'interrupted'}
    while args.wait and job['status'] not in terminal:
        time.sleep(1)
        job = request(args.url, '/api/position-update/' + job['id'])['job']
    if args.wait:
        print(json.dumps(job, ensure_ascii=False, indent=2))
    return 1 if job['status'] in {'error', 'conflict', 'interrupted', 'rejected'} else 0


if __name__ == '__main__':
    raise SystemExit(main())
