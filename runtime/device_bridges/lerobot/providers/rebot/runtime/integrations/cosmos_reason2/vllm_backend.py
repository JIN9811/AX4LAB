"""One local, owned Spark inference server. No automatic Transformers fallback."""
import base64
import json
import os
from pathlib import Path
import secrets
import subprocess
import time
import threading
import urllib.error
import urllib.request

from .config import (DEFAULT_QUESTION, PROFILES, ROOT, STATE, VLLM_CONTAINER,
                     VLLM_IMAGE, VLLM_OWNER, VLLM_PORT, vllm_command, weights_ready)


def docker(*args, timeout=30):
    result = subprocess.run(['docker', *args], text=True, capture_output=True, timeout=timeout)
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or result.stdout.strip())
    return result.stdout.strip()


def container_info():
    # Inspect selected fields only: environment contains the private API key.
    result = subprocess.run(['docker', 'inspect', '--format',
        '{{json .State}}\n{{json .Config.Labels}}\n{{json .Config.Image}}', VLLM_CONTAINER],
        text=True, capture_output=True, timeout=5)
    if result.returncode:
        if 'no such' in result.stderr.lower():
            return None
        raise RuntimeError('Cannot inspect the Cosmos container: ' + result.stderr.strip())
    state, labels, image = map(json.loads, result.stdout.splitlines())
    if (labels or {}).get(VLLM_OWNER) != str(ROOT):
        raise RuntimeError('Container name is occupied by another workspace; refusing to stop it.')
    return {'state': state, 'labels': labels, 'image': image}


class VllmEngine:
    backend = 'vllm'

    def __init__(self):
        self.profile = None
        self.stopping = threading.Event()
        self.creating = threading.Lock()

    def request(self, path, body=None, timeout=3):
        key = (STATE / 'vllm.env').read_text().strip().split('=', 1)[1]
        request = urllib.request.Request(f'http://127.0.0.1:{VLLM_PORT}' + path,
            data=None if body is None else json.dumps(body).encode(),
            headers={'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json'})
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return json.load(response)
        except urllib.error.HTTPError as exc:
            raise RuntimeError('vLLM HTTP ' + str(exc.code) + ': ' + exc.read(2048).decode(errors='replace')) from exc

    @property
    def model(self):
        if self.profile is None:
            return None
        try:
            models = self.request('/v1/models')['data']
            return self.profile if any(m['id'] == self.profile for m in models) else None
        except (OSError, RuntimeError, ValueError, KeyError):
            return None

    def load(self, profile='reason2'):
        if self.stopping.is_set():
            raise RuntimeError('Cosmos server is shutting down.')
        if not weights_ready(profile):
            raise RuntimeError(profile + ' weights are not downloaded.')
        info = container_info()
        same = (info and info['image'] == VLLM_IMAGE
                and info['labels'].get('ax4lab.cosmos.profile') == profile
                and info['labels'].get('ax4lab.cosmos.revision') == PROFILES[profile][1]
                and info['state']['Running'])
        if not same:
            if info:
                self.unload()
            available = next(int(line.split()[1]) * 1024 for line in Path('/proc/meminfo').read_text().splitlines()
                             if line.startswith('MemAvailable:'))
            if available < 32 * 1024**3:
                raise RuntimeError('Less than 32 GiB available for Cosmos Spark startup.')
            STATE.mkdir(parents=True, exist_ok=True)
            (STATE / 'vllm-cache').mkdir(exist_ok=True)
            envfile = STATE / 'vllm.env'
            if not envfile.exists():
                with os.fdopen(os.open(envfile, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), 'w') as file:
                    file.write('VLLM_API_KEY=' + secrets.token_urlsafe(32) + '\n')
            envfile.chmod(0o600)
            command = vllm_command(profile)
            (STATE / 'vllm-command.json').write_text(json.dumps(command, indent=2))
            with self.creating:
                if self.stopping.is_set():
                    raise RuntimeError('Cosmos server is shutting down.')
                result = subprocess.run(command, capture_output=True, text=True, timeout=30)
            if result.returncode:
                raise RuntimeError('vLLM startup failed: ' + result.stderr.strip())
        deadline = time.monotonic() + 900
        self.profile = profile
        while time.monotonic() < deadline:
            if self.stopping.is_set():
                raise RuntimeError('Cosmos server is shutting down.')
            if self.model is not None:
                return
            info = container_info()
            if not info or not info['state']['Running']:
                raise RuntimeError('vLLM exited during load; inspect docker logs ' + VLLM_CONTAINER)
            time.sleep(2)
        raise RuntimeError('vLLM loading timed out; inspect docker logs ' + VLLM_CONTAINER)

    def assess(self, path, question='', profile='reason2', reasoning=False):
        from .prompts import build_prompt, STATE_SCHEMA
        self.load(profile)
        prompt = build_prompt(path, question, reasoning)
        prompt['structured_decoding'] = not reasoning
        (Path(path).parent / 'prompt.json').write_text(json.dumps(prompt, indent=2))
        data = base64.b64encode(Path(path).read_bytes()).decode('ascii')
        body = {'model': profile, **prompt['sampling'], 'max_tokens': prompt['max_output_tokens'],
            'messages': [
                {'role': 'system', 'content': [{'type': 'text', 'text': prompt['system']}]},
                {'role': 'user', 'content': [
                    {'type': 'image_url', 'image_url': {'url': 'data:image/png;base64,' + data}},
                    {'type': 'text', 'text': prompt['user']}]}]}
        if not reasoning:
            body['response_format'] = {'type': 'json_schema', 'json_schema': {
                'name': 'grasp_observation', 'strict': True, 'schema': STATE_SCHEMA}}
        started = time.monotonic()
        raw = self.request('/v1/chat/completions', body, timeout=180)
        result = self.decode(raw, path, profile, time.monotonic() - started, state_only=not reasoning)
        return {**result, 'prompt_version': prompt['version'], 'reasoning': reasoning,
                'response_mode': prompt['response_mode']}

    def decode(self, raw, path, profile, elapsed, state_only=False):
        from .engine import parse_answer
        from .prompts import validate_assessment, parse_structured_answer
        # Preserve the external Cosmos response verbatim, even on parse failure.
        (Path(path).parent / 'raw-response.json').write_text(json.dumps(raw, ensure_ascii=False, indent=2))
        if raw.get('model') != profile:
            raise ValueError('vLLM returned a different model than requested.')
        choice = raw['choices'][0]
        if choice.get('finish_reason') != 'stop':
            raise ValueError('vLLM did not finish its answer: ' + str(choice.get('finish_reason')))
        answer = choice['message'].get('content') or ''
        final = answer.split('</think>')[-1]
        usage = raw['usage']
        (Path(path).parent / 'model-response.json').write_text(json.dumps({
            'profile': profile, 'backend': 'vllm', 'output_tokens': usage['completion_tokens'],
            'final_text': final if '<think>' not in final else None,
            'finished_reasoning': '<think>' not in final}, ensure_ascii=False, indent=2))
        model, revision = PROFILES[profile]
        parsed = (parse_structured_answer(answer, state_only=True) if state_only else
                  parse_structured_answer(answer) if profile == 'reason2' else validate_assessment(parse_answer(answer)))
        return {'assessment': parsed, 'model': model, 'revision': revision,
            'backend': 'vllm', 'server_image': VLLM_IMAGE,
            'generation_s': round(elapsed, 3), 'input_tokens': usage['prompt_tokens'],
            'output_tokens': usage['completion_tokens'], 'raw_response': raw,
            'advisory_only': True, 'motion_authorized': False}

    def unload(self):
        info = container_info()
        if info:
            if info['state']['Running']:
                docker('stop', '-t', '10', VLLM_CONTAINER)
            # Save logs before removing only our named container.
            logs = subprocess.run(['docker', 'logs', VLLM_CONTAINER], capture_output=True, text=True, timeout=10)
            (STATE / 'vllm-last.log').write_text(logs.stdout + logs.stderr)
            docker('rm', VLLM_CONTAINER)
        self.profile = None

    def shutdown(self):
        self.stopping.set()
        with self.creating:
            self.unload()
