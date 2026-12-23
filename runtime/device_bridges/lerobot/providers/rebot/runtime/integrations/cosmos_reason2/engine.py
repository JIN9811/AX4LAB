"""Official Qwen3-VL Transformers inference, bounded to one image/request."""
import gc
import json
from pathlib import Path
import time
from .config import DEFAULT_QUESTION, PROFILES, snapshot, weights_ready
from .prompts import build_prompt, validate_assessment, parse_structured_answer

PROMPT = (
    'You assess robot camera images. Do not give motion commands. '
    'Return only a concise final JSON object with keys state, evidence, limitations. '
    'state must be held, empty, or uncertain. evidence and limitations are arrays '
    'of short strings. Use uncertain whenever visibility is insufficient. '
    'Do not infer contact force, slip resistance, or safe execution from a still image.'
)


def parse_answer(text):
    # Reason models may wrap the final answer. Never mistake a partial reasoning
    # section or malformed JSON for a confirmed grasp.
    final = text.split('</think>')[-1]
    if '<think>' in final:
        raise ValueError('Model did not finish its final answer within the token limit.')
    decoder = json.JSONDecoder()
    for i, char in enumerate(final):
        if char != '{':
            continue
        try:
            value, _ = decoder.raw_decode(final[i:])
        except ValueError:
            continue
        if not isinstance(value, dict) or value.get('state') not in ('held', 'empty', 'uncertain'):
            continue
        # Reason 1 often writes one evidence string and omits limitations. This
        # is a representation difference, not an unknown/failed grasp verdict.
        result = {'state': value['state'], 'evidence': value.get('evidence'),
                  'limitations': value.get('limitations', [])}
        for key in ('evidence', 'limitations'):
            if isinstance(result[key], str):
                result[key] = [result[key]]
        if all(isinstance(result[k], list) and len(result[k]) <= 12
               and all(isinstance(s, str) and len(s) <= 1000 for s in result[k])
               for k in ('evidence', 'limitations')):
            return result
    raise ValueError('Model returned no valid grasp assessment JSON.')


class Engine:
    backend = 'transformers'
    def __init__(self):
        self.model = self.processor = None
        self.profile = None

    def load(self, profile='reason2'):
        if self.model is not None and self.profile == profile:
            return
        if not weights_ready(profile):
            raise RuntimeError(profile + ' weights are not downloaded.')
        if self.model is not None:
            self.unload()
        import torch
        from transformers import AutoProcessor, Qwen3VLForConditionalGeneration, Qwen2_5_VLForConditionalGeneration
        if not torch.cuda.is_available():
            raise RuntimeError('CUDA is unavailable; CPU fallback is disabled.')
        # GB10 shares host memory. Leave room for the already running simulator.
        available = next(int(line.split()[1]) * 1024 for line in open('/proc/meminfo')
                         if line.startswith('MemAvailable:'))
        if available < 24 * 1024**3:
            raise RuntimeError('Less than 24 GiB available; unload another model before loading Reason 2.')
        torch.set_num_threads(4)
        path = snapshot(profile)
        self.processor = AutoProcessor.from_pretrained(path, local_files_only=True)
        patch = 32 if profile == 'reason2' else 28
        self.processor.image_processor.size = {'shortest_edge': 256 * patch**2,
                                              'longest_edge': 768 * patch**2}
        self.processor.image_processor.min_pixels = 256 * patch**2
        self.processor.image_processor.max_pixels = 768 * patch**2
        cls = Qwen3VLForConditionalGeneration if profile == 'reason2' else Qwen2_5_VLForConditionalGeneration
        self.model = cls.from_pretrained(
            path, dtype=torch.bfloat16, device_map='cuda:0',
            attn_implementation='sdpa', local_files_only=True)
        self.model.eval()
        self.profile = profile

    def assess(self, path, question='', profile='reason2', reasoning=False):
        import torch
        self.load(profile)
        prompt = build_prompt(path, question, reasoning)
        # HF generate has no native presence_penalty or JSON grammar. Record
        # its actual sampling rather than pretending it is bit-identical.
        prompt['sampling']['presence_penalty'] = 0.0
        prompt['structured_decoding'] = False
        (Path(path).parent / 'prompt.json').write_text(json.dumps(prompt, indent=2))
        messages = [
            {'role': 'system', 'content': [{'type': 'text', 'text': prompt['system']}]},
            {'role': 'user', 'content': [
                {'type': 'image', 'image': str(path)},
                {'type': 'text', 'text': prompt['user']}]}]
        inputs = self.processor.apply_chat_template(messages, tokenize=True,
            add_generation_prompt=True, return_dict=True, return_tensors='pt').to(self.model.device)
        started = time.monotonic()
        torch.manual_seed(prompt['sampling']['seed'])
        with torch.inference_mode():
            outputs = self.model.generate(**inputs, max_new_tokens=prompt['max_output_tokens'], max_time=120,
                do_sample=True, temperature=prompt['sampling']['temperature'], top_p=prompt['sampling']['top_p'],
                top_k=20, repetition_penalty=1.0)
        generated = outputs[:, inputs.input_ids.shape[1]:]
        answer = self.processor.batch_decode(generated, skip_special_tokens=True)[0]
        raw = {'backend': 'transformers', 'text': answer,
               'input_tokens': inputs.input_ids.shape[1], 'output_tokens': generated.shape[1]}
        (Path(path).parent / 'raw-response.json').write_text(json.dumps(raw, ensure_ascii=False, indent=2))
        final_text = answer.split('</think>')[-1]
        # Keep the final answer for format troubleshooting, without exposing an
        # unfinished reasoning section as an assessment.
        (Path(path).parent / 'model-response.json').write_text(json.dumps({
            'profile': profile, 'output_tokens': generated.shape[1],
            'final_text': final_text if '<think>' not in final_text else None,
            'finished_reasoning': '<think>' not in final_text}, ensure_ascii=False, indent=2))
        eos = self.model.generation_config.eos_token_id
        eos = eos if isinstance(eos, list) else [eos]
        if not generated.numel() or int(generated[0, -1]) not in eos:
            raise ValueError('Transformers stopped before a completed final answer; inspect raw-response.json.')
        parsed = (parse_structured_answer(answer, state_only=True) if not reasoning else
                  parse_structured_answer(answer) if profile == 'reason2' else validate_assessment(parse_answer(answer)))
        model, revision = PROFILES[profile]
        return {'assessment': parsed, 'model': model, 'revision': revision, 'backend': self.backend,
                'prompt_version': prompt['version'], 'reasoning': reasoning, 'raw_response': raw,
                'response_mode': prompt['response_mode'],
                'generation_s': round(time.monotonic() - started, 3),
                'input_tokens': inputs.input_ids.shape[1], 'output_tokens': generated.shape[1],
                'advisory_only': True, 'motion_authorized': False}

    def unload(self):
        self.model = self.processor = None
        self.profile = None
        gc.collect()
        import torch
        if torch.cuda.is_available():
            torch.cuda.empty_cache()


from .vllm_backend import VllmEngine
