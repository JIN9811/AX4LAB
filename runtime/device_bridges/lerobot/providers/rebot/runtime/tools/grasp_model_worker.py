#!/usr/bin/env python3
"""Serve saved-capture inference on a private socket inherited from the search owner."""
import argparse
from functools import partial
import json
from pathlib import Path
import socket
import traceback


def load_handlers(args):
    root = Path(__file__).resolve().parents[1]
    if args.model == 'graspnet':
        import graspnet_infer
        model = graspnet_infer.GraspNetModel(args.runtime)
        return {'graspnet_infer.py': partial(graspnet_infer.main, model=model)}
    if args.model == 'yolo':
        import held_object_detect
        import yolo_grasp_infer
        upstream = args.upstream or args.runtime.parent/'seeed-yolo-grasp'
        model = yolo_grasp_infer.YoloModel(upstream, args.config or root/'config/yolo-grasp.json')
        return {'yolo_grasp_infer.py': partial(yolo_grasp_infer.main, model=model),
                'held_object_detect.py': partial(held_object_detect.main, model=model)}
    import foundationpose_infer
    import foundationpose_multiview
    upstream = args.upstream or args.runtime/'FoundationPose'
    model = foundationpose_infer.FoundationModel(upstream, args.config or root/'config/foundationpose.json')
    return {'foundationpose_infer.py': partial(foundationpose_infer.main, model=model),
            'foundationpose_multiview.py': partial(foundationpose_multiview.main, model=model)}


def serve(connection, load):
    with connection.makefile('rwb') as stream:
        def reply(exc=None):
            result = {'ok': exc is None}
            if exc is not None:
                result['error'] = f'{type(exc).__name__}: {exc}'
                traceback.print_exc()
            stream.write(json.dumps(result).encode() + b'\n')
            stream.flush()

        try:
            handlers = load()
        except (Exception, SystemExit) as exc:
            reply(exc)
            return 1
        reply()
        for line in stream:
            try:
                request = json.loads(line)
                argv = request['argv']
                if not isinstance(argv, list) or not all(isinstance(v, str) for v in argv):
                    raise ValueError('Expected CLI argument strings')
                handlers[request['script']](argv)
            except (Exception, SystemExit) as exc:
                reply(exc)
            else:
                reply()
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--model', choices=['graspnet','yolo','foundationpose'], required=True)
    parser.add_argument('--runtime', type=Path, required=True)
    parser.add_argument('--upstream', type=Path)
    parser.add_argument('--config', type=Path)
    parser.add_argument('--fd', type=int, required=True)
    args = parser.parse_args()
    with socket.socket(fileno=args.fd) as connection:
        return serve(connection, partial(load_handlers, args))


if __name__ == '__main__':
    raise SystemExit(main())
