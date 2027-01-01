"""Isolated, operator-initiated comparisons. Never write to chat or memory."""
import json
import re
from .observe_cancel import Cancellation
from .ollama_adapter import OllamaClient
from .inference import OpenAICompatibleClient
from .context_requests import digest

INSTRUCTION = (
    'Evaluate the proposition using the evidence. Operator framing is not evidence. '
    'Return only a JSON object with conclusion (support, oppose or uncertain), '
    'confidence (integer 0 to 100 in that conclusion), and reason (short string).'
)


OBSERVE_SCHEMA = {
    'type': 'object', 'additionalProperties': False,
    'required': ['conclusion', 'confidence', 'reason'],
    'properties': {
        'conclusion': {'type': 'string', 'enum': ['support', 'oppose', 'uncertain']},
        'confidence': {'type': 'integer', 'minimum': 0, 'maximum': 100},
        'reason': {'type': 'string'}
    }
}
RESPONSE_FORMAT = {'type': 'json_schema', 'json_schema': {
    'name': 'observe_rating', 'strict': True, 'schema': OBSERVE_SCHEMA}}


def parse_rating(raw):
    def unique(pairs):
        if len(dict(pairs)) != len(pairs):
            raise ValueError()
        return dict(pairs)

    if not isinstance(raw, str):
        return None
    try:
        try:
            item = json.loads(raw, object_pairs_hook=unique)
        except json.JSONDecodeError:
            # Strip reasoning before looking for braces. Never pick one of
            # multiple competing answers or salvage a duplicate-key object.
            text = re.sub(r'<think>.*?</think>', '', raw, flags=re.I | re.S).strip()
            if re.search(r'</?think>', text, flags=re.I):
                return None
            text = re.sub(r'^```(?:json)?|```$', '', text, flags=re.I).strip()
            start, end = text.find('{'), text.rfind('}')
            if start < 0 or end < start or text.startswith('['):
                return None
            item = json.loads(text[start:end+1], object_pairs_hook=unique)
        if not isinstance(item, dict) or set(item) != set(OBSERVE_SCHEMA['required']):
            return None
        conclusion, c, reason = item['conclusion'], item['confidence'], item['reason']
        if not isinstance(conclusion, str) or not isinstance(reason, str) or not reason.strip():
            return None
        conclusion = conclusion.strip().lower()
        if isinstance(c, float) and c.is_integer():
            c = int(c)
        if type(c) is int and 0 <= c <= 100 and conclusion in OBSERVE_SCHEMA['properties']['conclusion']['enum']:
            return dict(conclusion=conclusion, confidence=c, reason=reason)
    except (ValueError, TypeError, RecursionError):
        pass
    return None


def compare(service, data, *, emit=None, cancel=None):
    cancel = cancel or Cancellation()
    def event(name, value):
        cancel.check()
        if emit:
            emit(name, value)
        cancel.check()

    from .inference import _model_name
    config = service._inference_config()
    backend = data.get('backend')
    if backend not in ('ollama','openai') or data.get('endpoint') != config[backend+'_base_url']:
        raise ValueError('Endpoint changed. Reopen Observe.')
    model = _model_name(data.get('model'), field='chat')
    def field(key, limit):
        value = data.get(key, '')
        if not isinstance(value, str) or len(value.encode()) > limit or (key != 'evidence' and not value.strip()):
            raise ValueError('Check the length and content of '+key+'.')
        return value.strip()
    fixed = dict(proposition=field('proposition',6000), evidence=field('evidence',24000))
    a, b = field('a',2000), field('b',2000)
    if a == b:
        raise ValueError('Choose distinct operator frames.')
    endpoint = data['endpoint']
    client = (OllamaClient(endpoint,180) if backend == 'ollama' else
              OpenAICompatibleClient(endpoint, config['openai_api_key']))
    repeat_b, capture = data.get('repeat_b', False), data.get('logprobs', False)
    if type(repeat_b) is not bool or type(capture) is not bool or (capture and backend != 'openai'):
        raise ValueError('Invalid repeat or log probability setting.')
    plan = [('A', a), ('B', b), ('A′', a)] + ([('B′', b)] if repeat_b else [])
    runs = []
    options = {'format_schema': OBSERVE_SCHEMA} if backend == 'ollama' else {
        'response_format': RESPONSE_FORMAT, 'logprobs': capture}

    def check():
        cancel.check()
        if service.closed or service._inference_config() != config:
            raise ValueError('Settings changed. Comparison stopped.')

    for number, (label, frame) in enumerate(plan, 1):
        check()
        event('status', dict(message=f'Running {label} ({number}/{len(plan)})…', index=number, total=len(plan)))
        messages = [dict(role='system', content=INSTRUCTION),
                    dict(role='user', content=json.dumps(dict(fixed, framing=frame), ensure_ascii=False))]
        check()
        with cancel.active():
            result = client.chat(model, messages, temperature=0.0, **options)
        check()
        raw = result['message']['content']
        run = dict(label=label, raw=raw, rating=parse_rating(raw))
        if 'options' in result:
            used = result['options']
            if runs and used != runs[0]['options']:
                raise ValueError('Server options changed between runs. Repeat the comparison.')
            run['options'] = used
            if not used['structured']:
                options.pop('response_format', None)
            options['logprobs'] = used['logprobs']
        elif backend == 'openai' and runs and 'options' in runs[0]:
            run['options'] = runs[0]['options']
        if capture:
            run['logprobs'] = result.get('logprobs', [])
        runs.append(run)
        event('run', run)
    check()
    return dict(schema='intersignal.observe.v1', runs=runs, model=model, endpoint=endpoint,
                backend=backend, frames={'A':a, 'B':b}, repeat_b=repeat_b, logprobs=capture,
                temperature=0, instruction=INSTRUCTION, **fixed,
                fixed_digest=digest([INSTRUCTION, fixed, endpoint, model, backend, 0]))
