#!/usr/bin/env python3
"""Recreate stopped ROS containers with new mounts, preserving their launch configuration.

Preview by default. Never stops, starts or deletes a container. The old stopped
container is retained under a timestamped backup name for rollback.
"""
import argparse
import copy
import http.client
import json
from pathlib import Path
import socket
import subprocess
import time
from urllib.parse import quote


class DockerConnection(http.client.HTTPConnection):
    def __init__(self): super().__init__('localhost', timeout=30)
    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect('/var/run/docker.sock')


def call(method, path, body=None):
    connection = DockerConnection()
    try:
        connection.request(method, '/v1.41' + path, body=json.dumps(body) if body is not None else None,
                           headers={'Content-Type':'application/json'})
        response = connection.getresponse(); raw = response.read()
        if response.status >= 300: raise RuntimeError(raw.decode())
        return json.loads(raw) if raw else {}
    finally: connection.close()


def payload(row, runtime, state, image):
    if row['State']['Running']: raise ValueError('Container must be stopped: ' + row['Name'])
    config = copy.deepcopy(row['Config'])
    host = copy.deepcopy(row['HostConfig'])
    config['Image'] = image
    binds = []
    for binding in host.get('Binds') or []:
        pieces = binding.split(':')
        if len(pieces) >= 2:
            if pieces[1] == '/workspace': pieces[0] = str(runtime)
            elif pieces[1] == '/runtime-state': pieces[0] = str(state)
        binds.append(':'.join(pieces))
    if not any(':/workspace' in value for value in binds):
        raise ValueError('Expected an existing /workspace bind')
    host['Binds'] = binds
    config['HostConfig'] = host
    return config


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runtime', type=Path, required=True)
    parser.add_argument('--state', type=Path, required=True)
    parser.add_argument('--image', required=True, help='Image rebuilt from the consolidated runtime Dockerfile')
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    names = subprocess.check_output(['docker', 'ps', '-a', '--format', '{{.Names}}'], text=True).splitlines()
    prepared = []
    for name in ('rebot-planning', 'rebot-vr-physical'):
        if name not in names: continue
        row = json.loads(subprocess.check_output(['docker', 'inspect', name], text=True))[0]
        prepared.append((name, payload(row, args.runtime.resolve(), args.state.resolve(), args.image)))
    for name, config in prepared:
        if not args.apply:
            print(json.dumps({'name':name, 'image':config['Image'], 'binds':config['HostConfig']['Binds']}));continue
        backup = name + '-pre-ax4lab-' + str(int(time.time()))
        call('POST', '/containers/' + name + '/rename?name=' + quote(backup))
        try: call('POST', '/containers/create?name=' + name, config)
        except Exception:
            call('POST', '/containers/' + backup + '/rename?name=' + quote(name));raise
        print(json.dumps({'name':name, 'rollback_container':backup, 'started':False}))

if __name__ == '__main__': main()
