"""Route the continuation of each solved pickup back to its own native lane."""
from concurrent.futures import ThreadPoolExecutor
import json
from threading import Event


class ContinuationLane:
    """Only planning files cross the bind mount. No second worker or ROS commands."""
    plan_after_rank = True
    # Validation uses the same native lane and the same swept finger samples.
    platen_sweeps = True

    def __init__(self, folder, finished):
        self.folder = folder
        self.finished = finished
        self.sequence = 0
        self.world = None
        self.retreat_world = None

    def same_world(self, scene, *, retreat=False):
        objects = scene.world.collision_objects
        world = self.retreat_world if retreat else self.world
        return (world is not None and not scene.robot_state.is_diff
                and world[0] is scene.world.octomap and len(objects) == len(world[1])
                and all(old is new for old, new in zip(world[1], objects)))

    def _send(self, **message):
        path = self.folder / f'request-{self.sequence}'
        temp = path.with_suffix('.tmp')
        temp.write_text(json.dumps(message))
        temp.replace(path)
        self.sequence += 1

    def plan(self, mounted, canceled):
        if self.finished.is_set() or canceled():
            raise InterruptedError('Connected route canceled')
        reply = self.folder / f'reply-{self.sequence}'
        self._send(directory=mounted)
        # The native worker owns this subdirectory until it replies or all
        # lanes have drained. Never delete it under an in-flight planner.
        while not reply.exists():
            if self.finished.wait(.003):
                raise InterruptedError('Connected route superseded')
        result = json.loads(reply.read_text())
        if not result['ok']:
            reason = result['error'].removeprefix('MTC planning failed: ')
            raise RuntimeError('MTC planning failed: ' + reason)


def plan_connected(planner, host, mounted, canceled, prepare):
    """Keep the resident worker's request lock across the entire competition."""
    finished = Event()
    fatal = Event()
    errors = []

    def failed(future):
        error = future.exception()
        if error is not None:
            errors.append(error)
            fatal.set()

    def complete(folder):
        lane = ContinuationLane(folder, finished)
        # The native continuation borrows its parent's pipeline. It can still
        # consume a ranked queue one graph at a time on that same snapshot.
        lane.candidate_queue = getattr(planner, 'candidate_queue', False) is True
        lane.plan_after_rank = getattr(planner, 'plan_after_rank', False) is True
        try:
            prepare(lane)
            lane._send(accepted=True)
        except Exception as error:
            if finished.is_set() or canceled():
                return
            if isinstance(error, RuntimeError) and str(error).startswith('MTC planning failed:'):
                lane._send(accepted=False, error=str(error).removeprefix('MTC planning failed: '))
            else:
                raise

    def monitor(pool):
        seen = set()
        try:
            while not finished.wait(.004):
                for marker in host.glob('candidate_*/pickup.ready'):
                    if marker not in seen:
                        seen.add(marker)
                        pool.submit(complete, marker.parent).add_done_callback(failed)
        except Exception as error:
            errors.append(error)
            fatal.set()

    # Native concurrency is capped at four independent planning pipelines.
    with ThreadPoolExecutor(max_workers=5, thread_name_prefix='mtc-route') as pool:
        listener = pool.submit(monitor, pool)
        try:
            planner.plan(mounted, lambda: canceled() or fatal.is_set())
        except InterruptedError:
            if errors:
                raise errors[0]
            raise
        finally:
            finished.set()
            listener.result()
    if errors:
        raise errors[0]
