"""Describe a LeRobot deployment without admitting a session or opening any devices."""
import json
import math
import sys
from uuid import uuid4


def discover(endpoint):
    """Read a single ready server's contract. Never admit or start a session."""
    from lerobot.remote_inference.codec import decode_message, encode_message
    from lerobot.remote_inference.protocol import Envelope, MessageType, deployment_prefix
    from lerobot.transport import ZenohConfig, ZenohTransport, validate_reply

    transport = ZenohTransport(ZenohConfig(mode="peer", connect_endpoints=[endpoint], open_timeout_s=3))
    request = Envelope(MessageType.DESCRIBE, request_id=uuid4().hex)
    prefix = deployment_prefix("any").rsplit("/", 1)[0]
    try:
        transport.open()
        # A wildcard querier does not match individual LeRobot queryables.
        # Discover their native presence tokens, then issue an exact DESCRIBE.
        servers = {str(reply.ok.key_expr).split("/")[-4] for reply in
                   transport.session.liveliness().get(prefix + "/*/instances/*/alive", timeout=3)
                   if reply.ok is not None}
        if not servers:
            raise ValueError("No active LeRobot model on this server")
        if len(servers) != 1:
            raise ValueError("Multiple models on this server. Select a specific deployment.")
        deployment = servers.pop()
        key = deployment_prefix(deployment) + "/describe"
        ready = {}
        for payload in transport.query(key, encode_message(request), 3):
            response = decode_message(payload)
            validate_reply(response, request, MessageType.DESCRIPTOR, check_instance=False)
            item = response.body
            if (item.get("deployment") == deployment and item.get("ready")
                    and item.get("instance_id") == response.instance_id):
                ready[response.instance_id] = item
        if not ready:
            raise ValueError("No model ready on this server")
        if len(ready) != 1:
            raise ValueError("Multiple deployments found. Select a specific deployment.")
        model = next(iter(ready.values()))
        rate = 1 / model["capabilities"]["action_interval"]
        if not math.isclose(rate, round(rate), rel_tol=1e-6):
            raise ValueError("Deployment requires fractional FPS")
        return dict(deployment=model["deployment"], semantics=model["semantics"],
                    expected_artifact=model["artifact_identity"], fps=round(rate))
    finally:
        transport.close()


def describe(spec):
    from lerobot.inference import ExecutionMode, RemoteInferenceConfig
    from lerobot.remote_inference import RemoteClient

    contract = None
    if "endpoint" in spec:
        contract = discover(spec["endpoint"])
        spec = {"fps": contract["fps"], "client": dict(endpoint=spec["endpoint"],
                **{k: v for k, v in contract.items() if k != "fps"})}
    config = RemoteInferenceConfig(**spec["client"], handshake_timeout_s=3.0)
    client = RemoteClient.connect(config)
    try:
        caps = client.capabilities
        if client.descriptor["semantics"] != config.semantics:
            raise ValueError("Robot semantics mismatch")
        if ExecutionMode.CHUNK not in caps.modes:
            raise ValueError("Chunk mode unavailable")
        if not math.isclose(caps.action_interval, 1 / spec["fps"], rel_tol=1e-6):
            raise ValueError(f"Deployment expects {1 / caps.action_interval:g} Hz")
        return {"ok": True, "contract": contract,
                "message": f"{config.deployment} ready · {spec['fps']} Hz · {caps.execution_steps} actions"}
    finally:
        client.close()


if __name__ == "__main__":
    try:
        result = describe(json.loads(sys.argv[1]))
    except (ImportError, ModuleNotFoundError) as exc:
        result = {"ok": False, "error": f"Remote client unavailable: {exc}"}
    except (ConnectionError, TimeoutError):
        result = {"ok": False, "error": "No response. Check the policy server and tunnel."}
    except Exception as exc:
        result = {"ok": False, "error": str(exc)[:240]}
    print(json.dumps(result))
