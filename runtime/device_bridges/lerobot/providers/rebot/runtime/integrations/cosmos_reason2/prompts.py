"""Versioned AX4LAB observation prompt following the NVIDIA Reason 2 cookbook."""
import json
import re
from pathlib import Path

VERSION = 'ax4lab-grasp-2026-12-04-v4'
STATE_VERSION = 'ax4lab-grasp-2026-12-04-state-v1'
SOURCE = 'https://nvidia-cosmos.github.io/cosmos-cookbook/core_concepts/prompt_guide/reason_guide.html'
SYSTEM = 'You are a helpful assistant.'
SCHEMA = {'type': 'object', 'properties': {
    'evidence': {'type': 'array', 'minItems': 1, 'maxItems': 3,
                 'items': {'type': 'string', 'minLength': 1, 'maxLength': 400}},
    'limitations': {'type': 'array', 'maxItems': 3,
                   'items': {'type': 'string', 'minLength': 1, 'maxLength': 400}},
    'state': {'type': 'string', 'enum': ['held', 'empty', 'uncertain']}},
    'required': ['evidence', 'limitations', 'state'], 'additionalProperties': False}
STATE_SCHEMA = {'type': 'object', 'properties': {
    'state': {'type': 'string', 'enum': ['held', 'empty', 'uncertain']}},
    'required': ['state'], 'additionalProperties': False}

TASK = '''Context: One RGB image from a laboratory robot camera. The scene may contain a table, printer, testing instrument, workpiece, and another robot arm. A workpiece is not necessarily being grasped.

Target: {target}
If another robot gripper is visible, do not report its grasp as the target gripper's grasp.

Task: Describe visible evidence about the target gripper pads and workpiece, then classify the target gripper's visual grasp state.

Criteria:
- held: a workpiece is visibly bracketed by the target's opposing pads in a grasp-like arrangement. This is visual evidence only, not verified force or stable holding.
- empty: the target's gripping gap is clearly visible and empty, or the target is visibly open and separated from the workpiece. Another gripper holding a workpiece does not make this target held.
- uncertain: the target, gripping gap, or workpiece relationship is hidden, cropped out, ambiguous, or cannot be distinguished from approaching a supported workpiece.

Describe only visible evidence. Do not infer lifting, motion, force, friction, or stability from a single still image. Do not issue robot commands. Inability to measure force alone is not evidence that the gripper is empty.

Output one JSON object. Write evidence first, limitations next, and state last. Provide 1-3 short specific visual observations and 0-3 short limitations. Use no Markdown.
Fields: evidence (array of strings), limitations (array of strings), state (exactly held, empty, or uncertain).'''


def build_prompt(path, question='', reasoning=False):
    metadata = Path(path).parent / 'observation.json'
    camera = json.loads(metadata.read_text()).get('camera', 'unknown') if metadata.exists() else 'unknown'
    if camera in ('left_wrist', 'right_wrist'):
        target = ("The camera's own gripper: the foreground pair of fingers entering the image from the bottom. "
                  "Do not assess a different arm's gripper in the background. If its gripping gap cannot be seen, use uncertain.")
    else:
        target = ('The gripper identified by the task context below. If multiple grippers are visible '
                  'and the target is unspecified or ambiguous, use uncertain.')
    prompt = TASK.format(target=target)
    if not reasoning:
        prompt = prompt.split('\n\nOutput one JSON object.')[0]
        prompt = prompt.replace(
            'Task: Describe visible evidence about the target gripper pads and workpiece, then classify the target gripper\'s visual grasp state.',
            'Task: Classify the target gripper\'s visual grasp state from the visible pads and workpiece.')
        prompt += ('\n\nOutput exactly one JSON object with only the key "state". '
                   'Its value must be "held", "empty", or "uncertain". '
                   'Do not output explanations, evidence, limitations, Markdown, or reasoning.')
    if question:
        prompt += '\n\nAdditional task context/question:\n' + question
    if reasoning:
        prompt += ('\n\nAnswer using this format: <think> Briefly assess the visible evidence in at most two sentences. '
                   '</think> Write the final JSON immediately after </think>.')
    else:
        prompt += '\nReturn only the JSON object.'
    # Official cookbook sampling defaults, with a fixed seed for comparison.
    sampling = {'temperature': .6 if reasoning else .7, 'top_p': .95 if reasoning else .8,
                'top_k': 20, 'presence_penalty': 0.0 if reasoning else 1.5,
                'repetition_penalty': 1.0, 'seed': 42}
    return {'version': VERSION if reasoning else STATE_VERSION, 'source': SOURCE, 'system': SYSTEM, 'user': prompt,
            'camera': camera, 'reasoning': reasoning, 'sampling': sampling,
            'response_mode': 'detailed' if reasoning else 'state',
            'max_output_tokens': 1024 if reasoning else 32}


def validate_assessment(value):
    if (not isinstance(value, dict) or set(value) != {'state', 'evidence', 'limitations'}
            or not isinstance(value.get('evidence'), list) or not isinstance(value.get('limitations'), list)
            or value.get('state') not in ('held', 'empty', 'uncertain')
            or not 1 <= len(value.get('evidence', [])) <= 3
            or len(value.get('limitations', [])) > 3
            or any(not isinstance(s, str) or not s.strip() or len(s) > 400
                   for k in ('evidence', 'limitations') for s in value.get(k, []))):
        raise ValueError('Cosmos did not provide the required short visual evidence; inspect raw-response.json.')
    return value


def parse_structured_answer(text, state_only=False):
    final = text.split('</think>')[-1].strip()
    if '<think>' in final:
        raise ValueError('Cosmos reasoning was truncated before a final answer.')
    if final.startswith('<answer>') and final.endswith('</answer>'):
        final = final[len('<answer>'):-len('</answer>')].strip()
    fenced = re.fullmatch(r'```(?:json)?\s*(.*?)\s*```', final, re.S)
    if fenced:
        final = fenced.group(1)
    value = json.loads(final)
    if state_only:
        if (not isinstance(value, dict) or set(value) != {'state'}
                or value['state'] not in ('held', 'empty', 'uncertain')):
            raise ValueError('Expected only state: held, empty, or uncertain.')
        return value
    return validate_assessment(value)
