from pathlib import Path
import json

ROOT = Path(__file__).resolve().parents[2]
STATE = ROOT / '.runtime/cosmos-reason2'
ENV = Path.home() / '.local/share/ax4lab/cosmos-reason2'
MODEL = 'nvidia/Cosmos-Reason2-8B'
REVISION = 'a9fae2cf89dc64db96b12860417f0eb403013bb9'
PROFILES = {
    'reason2': (MODEL, REVISION),
    'reason1': ('nvidia/Cosmos-Reason1-7B', '3210bec0495fdc7a8d3dbb8d58da5711eab4b423'),
}
PORT = 8791
CAMERAS = ('front', 'left_wrist', 'right_wrist')
TARGETS = ('physical', 'isaac')
VLLM_CONTAINER = 'ax4lab-cosmos-vllm'
VLLM_PORT = 8792
# Locally verified ARM64 / CUDA 13 / vLLM 0.20.0. Never resolve a moving tag.
VLLM_IMAGE = 'vllm/vllm-openai@sha256:04563c302537a91aa49ebdfbceda96111c5712275999b7e8804fa598f0b5641d'
VLLM_OWNER = 'ax4lab.cosmos-reason'


def settings():
    path = STATE / 'settings.json'
    value = json.loads(path.read_text()) if path.exists() else {}
    backend = value.get('backend', 'vllm')
    if backend not in ('vllm', 'transformers'):
        raise ValueError('Unknown Cosmos backend: ' + str(backend))
    idle = value.get('idle_unload_s', 0 if backend == 'vllm' else 300)
    if type(idle) is not int or idle < 0:
        raise ValueError('idle_unload_s must be a nonnegative integer (0 keeps the model resident).')
    return {'backend': backend, 'idle_unload_s': idle}


def vllm_command(profile):
    model, revision = PROFILES[profile]
    cached = 'models--' + model.replace('/', '--')
    patch = 32 if profile == 'reason2' else 28
    return ['docker', 'run', '-d', '--name', VLLM_CONTAINER,
        '--label', VLLM_OWNER + '=' + str(ROOT),
        '--label', 'ax4lab.cosmos.profile=' + profile,
        '--label', 'ax4lab.cosmos.revision=' + revision,
        '--gpus', 'all', '--cpus', '8', '--shm-size', '2g', '--memory', '40g', '--memory-swap', '40g',
        '-p', f'127.0.0.1:{VLLM_PORT}:8000',
        '-v', str(Path.home() / '.cache/huggingface/hub') + ':/models:ro',
        '-v', str(STATE / 'vllm-cache') + ':/root/.cache/vllm',
        '--env-file', str(STATE / 'vllm.env'),
        '-e', 'HF_HUB_OFFLINE=1', '-e', 'OMP_NUM_THREADS=4',
        '-e', 'TRITON_PTXAS_PATH=/usr/local/cuda/bin/ptxas',
        VLLM_IMAGE, f'/models/{cached}/snapshots/{revision}',
        '--served-model-name', profile, '--host', '0.0.0.0', '--port', '8000',
        '--dtype', 'bfloat16', '--max-model-len', '4096', '--max-num-seqs', '1',
        '--max-num-batched-tokens', '1024', '--kv-cache-memory-bytes', str(2 * 1024**3),
        '--gpu-memory-utilization', '0.30', '--limit-mm-per-prompt', '{"image":1,"video":0}',
        '--mm-processor-cache-gb', '0.25',
        '--mm-processor-kwargs', json.dumps({'min_pixels': 256 * patch**2, 'max_pixels': 768 * patch**2}),
        '--compilation-config', '{"cudagraph_capture_sizes":[1],"max_cudagraph_capture_size":1}',
        '--safetensors-load-strategy', 'eager', '--generation-config', 'vllm']
DEFAULT_QUESTION = (
    'Assess the gripper and specimen in this image. Is a specimen visibly held '
    'between the fingers, is the gripper visibly empty, or is it uncertain? '
    'A closed gripper alone does not prove a grasp. Occlusion or an object resting '
    'on a support can make this uncertain. Give only visible evidence. '
    'This is a visual observation, not a force/contact measurement.'
)


def snapshot(profile='reason2'):
    from huggingface_hub import snapshot_download
    model, revision = PROFILES[profile]
    return snapshot_download(model, revision=revision, local_files_only=True)


def weights_ready(profile='reason2'):
    try:
        import json
        path = Path(snapshot(profile))
        index = json.loads((path / 'model.safetensors.index.json').read_text())
        shards = set(index['weight_map'].values())
        return bool(shards) and all((path / shard).is_file() for shard in shards)
    except (OSError, ValueError, KeyError):
        return False
