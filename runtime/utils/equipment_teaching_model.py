"""Explicit model adapter for source-only teaching; reuses the application client."""
import json
import base64
import time
import re
import httpx

from backends.openai_client import OpenAIBackend
from backends.vllm_client import VLLMBackend
from backends.llm_backend import LLMImageInput


def model_matches(expected, actual):
    return actual == expected or bool(re.fullmatch(re.escape(expected) + r'-\d{4}-\d{2}-\d{2}', actual))


async def generate_with_target(target, prompt, *, api_key='', images=None):
    if images is None:
        images = [LLMImageInput(data=base64.b64decode(item['data_base64']),
            mime_type=item['mime_type'], label=item['source_id']) for item in prompt.get('images', [])]
    backend_type = OpenAIBackend if target.get('provider') == 'openai' else VLLMBackend
    started = time.monotonic()
    settings = {'max_output_tokens': int(target.get('max_output_tokens', 8000))}
    if target.get('protocol') == 'ollama':
        # The OpenAI-compatible route cannot reliably set Ollama's context size.
        # A per-request context prevents silent truncation without changing server defaults.
        context_tokens = int(target.get('context_tokens', 65536))
        if not 16384 <= context_tokens <= 262144: raise ValueError('invalid context token budget')
        settings.update({'thinking': bool(target.get('thinking', False)), 'context_tokens': context_tokens})
        settings['structured_output'] = bool(prompt.get('output_schema'))
        payload = {'model': target['model'], 'stream': True, 'think': settings['thinking'],
            'format': prompt.get('output_schema') or 'json',
            'options': {'num_ctx': context_tokens, 'num_predict': settings['max_output_tokens'], 'temperature': 0.2},
            'messages': [{'role': 'system', 'content': prompt['system']},
                         {'role': 'user', 'content': prompt['user'],
                          'images': [image.base64_data() for image in images]}]}
        if prompt.get('review'):
            review = prompt['review']
            payload['messages'][1]['content'] = prompt['source_user']
            payload['messages'].extend([
                {'role': 'assistant', 'content': json.dumps(review['previous_draft'], ensure_ascii=False)},
                {'role': 'user', 'content': json.dumps({key: value for key, value in review.items()
                                                      if key != 'previous_draft'}, ensure_ascii=False)},
            ])
            settings['source_review_transport'] = 'conversation'
        chunks = []
        native = {}
        async with httpx.AsyncClient(timeout=1200, follow_redirects=False, trust_env=False) as client:
            async with client.stream('POST', target['base_url'].removesuffix('/v1') + '/api/chat', json=payload) as response:
                response.raise_for_status()
                async for line in response.aiter_lines():
                    if not line.strip(): continue
                    chunk = json.loads(line)
                    if chunk.get('error'): raise RuntimeError('native model generation failed')
                    if chunk.get('model') and not model_matches(target['model'], chunk['model']):
                        raise ValueError('response model identity does not match requested target')
                    chunks.append(chunk.get('message', {}).get('content', ''))
                    if chunk.get('done'): native = chunk
        if not native: raise ValueError('model output is incomplete')
        raw = {'model': native.get('model'), 'choices': [{'finish_reason': native.get('done_reason')}],
               'usage': {'prompt_tokens': native.get('prompt_eval_count'),
                         'completion_tokens': native.get('eval_count'), 'context_tokens': context_tokens,
                         'native_timings_s': {key: native[key] / 1e9 for key in (
                             'total_duration', 'load_duration', 'prompt_eval_duration', 'eval_duration')
                             if isinstance(native.get(key), (int, float))}}}
        output_text = ''.join(chunks)
    else:
        backend = backend_type(base_url=target['base_url'], api_key=api_key or 'local', timeout_s=600)
        response = await backend.complete(model=target['model'], system_prompt=prompt['system'],
            user_prompt=prompt['user'], metadata={'max_tokens': settings['max_output_tokens'], 'response_format': 'json_object'},
            images=images)
        raw = response.raw or {}
        output_text = response.text
    actual_model = str(raw.get('model') or '')
    expected = target['model']
    if not actual_model or not model_matches(expected, actual_model):
        raise ValueError('response model identity does not match requested target')
    choice = (raw.get('choices') or [{}])[0]
    if choice.get('finish_reason') not in ('stop', 'end_turn'):
        raise ValueError('model output is incomplete')
    text = output_text.strip()
    if text.startswith('```') and text.endswith('```'):
        text = text.split('\n', 1)[1].rsplit('```', 1)[0].strip()
    result = json.loads(text)
    if not isinstance(result, dict): raise ValueError('model must return an object')
    return result, {'target': target['id'], 'requested_model': expected, 'model': actual_model,
        'usage': raw.get('usage', {}), 'elapsed_s': round(time.monotonic() - started, 3),
        'fallback_used': False, 'image_count': len(images or []), 'generation_settings': settings}
