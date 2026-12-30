# VLA in the task editor

Add **VLA** to a workflow, alongside MTC actions. It is a behavior-tree action, not a MoveIt planning stage. It does not choose a robot or modify a calibration. Simulation validates the workflow without sending commands to a worker.

## Start the worker

From the AX4LAB repository root, in the LeRobot environment:

```sh
python runtime/scripts/lerobot_mtc_vla.py --model-root /path/to/checkpoints
```

Omit `--model-root` to use the saved rollout checkpoint and the repository's `runtime/models/` directory. Repeat it for multiple roots. The worker listens locally on the task console's data socket. It does not open devices on startup.

## Select and reuse a model

- **Use recording instruction…** appears for **Play loaded**, **Load & play** and live playback. It lists collection presets and single-task instructions from recent training exports. Selecting one fills the existing instruction field. During live playback, press **Apply instruction** to send it. Free text works independently of the recorder.
- Use the same checkpoint for instructions it has learned, such as `X PICK` and `Y PICK`. The menu lists labels, not model capabilities. See [training from motion recordings](motion-episodes.md#use-a-shared-vla-policy).
- **Local → Load:** select `model.safetensors` from a LeRobot checkpoint. Keep `config.json`, both policy processor JSON files, and the referenced assets beside the weights.
- **Managed remote → Load:** choose a server and a local `model.safetensors`. The worker transfers the weights, processors and model configuration over SSH. Training data and robot settings stay local. The worker uses the training dataset's `meta/info.json` to recover feature names and FPS. If the dataset moved, place a copy of this metadata at `meta/info.json` inside the checkpoint folder. A fully specified model configuration can supply these fields instead.
- **Existing remote server:** leave the model field empty to bind to an already running deployment. Verify its device on that host; the standard LeRobot descriptor does not establish GPU residency.
- **Play loaded:** select the same target. Leave the model field empty to reuse its loaded checkpoint. **Load & play** combines these actions. A worker holds one model at a time.
- **Live instruction:** apply a new instruction during playback. It is scoped to that run, node and playback, including for repeated nodes. Saving another instruction in the editor changes future runs.
- **Unload:** release the local policy or client binding. Only a server and tunnel launched by this worker are stopped. The remote file cache is retained.

## Managed GPU host

Local inference and the managed server require CUDA. The remote host runs LeRobot with a compatible CUDA build of PyTorch in `<directory>/venv` and offline model assets under `<directory>/hf`. Checkpoints are verified by SHA-256 and stored under `<directory>/ax4lab-checkpoints`. No CPU inference fallback is configured.

Register a loopback Zenoh address such as `tcp/127.0.0.1:17447` in **Inference servers**. In the operator's private `memory/lerobot_vla_workers.json`, map the endpoint ID from `GET /api/lerobot/remote-endpoints` to its authenticated SSH destination:

```json
{
  "example-id": {
    "ssh": "operator@gpu-host",
    "directory": "/home/operator/ax4lab-vla",
    "known_hosts": "/path/to/verified_known_hosts",
    "control_path": "/path/to/private-directory/ssh-control"
  }
}
```

The GUI cannot supply SSH commands or credentials. Use a verified SSH host key and an SSH agent, or keep an authenticated SSH master open in a second terminal. For the latter, use the same destination and paths as the private settings:

```sh
ssh -MN -S /path/to/private-directory/ssh-control -o UserKnownHostsFile=/path/to/verified_known_hosts -o StrictHostKeyChecking=yes operator@gpu-host
```

Leave the loopback forwarding port free before starting **Load**. Do not assign a separate robot to a compute host. Each checkpoint supplies its own feature layout; bind the physical robot only for playback.

## Bind only for playback

For a real rollout, start the worker with `--robot-config /path/to/binding.json`. Supply a LeRobot robot configuration in the `robot` field and the local control rate in `fps`. Only legacy pinned targets may also need `profile_id`. The remote descriptor provides the action rate for remote playback. The selected robot must supply the observations and action layout expected by the checkpoint. Duration is in seconds; zero runs until canceled.
