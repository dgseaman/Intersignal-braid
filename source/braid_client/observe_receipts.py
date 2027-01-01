"""Full local receipts are separate from model-facing memory fields."""
import json
from .context_requests import digest
from .observe import INSTRUCTION, parse_rating


def validated(value):
    if not isinstance(value, dict) or value.get('schema') != 'intersignal.observe.v1':
        raise ValueError('Invalid Observe receipt.')
    fixed = {key: value[key] for key in ('proposition', 'evidence')}
    expected = digest([INSTRUCTION, fixed, value['endpoint'], value['model'], value['backend'], 0])
    if (value.get('instruction') != INSTRUCTION or value.get('temperature') != 0 or
            expected != value.get('fixed_digest') or set(value['frames']) != {'A','B'}):
        raise ValueError('Observe inputs changed.')
    labels = ['A','B','A′'] + (['B′'] if value.get('repeat_b') else [])
    if [run['label'] for run in value['runs']] != labels:
        raise ValueError('Only completed comparisons can be saved.')
    for run in value['runs']:
        if not isinstance(run['raw'], str) or json.dumps(parse_rating(run['raw']), sort_keys=True) != json.dumps(run['rating'], sort_keys=True):
            raise ValueError('Observe rating differs from the raw response.')
    return value


def summary(receipt):
    lines = [receipt['proposition'][:400], 'Model: '+receipt['model']]
    for key, frame in receipt['frames'].items():
        lines.append(key+' · '+frame[:170])
    for run in receipt['runs']:
        r = run['rating']
        lines.append(run['label']+' · '+(f"{r['conclusion']} ({r['confidence']}%)" if r else 'Unscored'))
    lines.extend(['Confidence is self-reported.', 'Fixed inputs: '+receipt['fixed_digest']])
    return '\n'.join(lines)


def attach(db, ident, receipt):
    db.execute('CREATE TABLE IF NOT EXISTS observe_receipts (capsule TEXT PRIMARY KEY, body TEXT NOT NULL)')
    db.execute('''CREATE TRIGGER IF NOT EXISTS observe_forget AFTER DELETE ON m21_capsules
                  BEGIN DELETE FROM observe_receipts WHERE capsule=OLD.id; END''')
    body = json.dumps(receipt, ensure_ascii=False, allow_nan=False)
    if len(body.encode()) > 3_000_000:
        raise ValueError('Receipt exceeds the local save limit. Copy JSON instead.')
    db.execute('INSERT INTO observe_receipts VALUES (?,?)', (ident, body))


def _preview(value, limit):
    if not isinstance(value, str):
        return ''
    text = ' '.join(value.split())
    return text if len(text) <= limit else text[:limit-1]+'…'


def _list_items(rows):
    # Read one receipt at a time. Never send full text, endpoints or raw runs
    # to the dropdown. Alpha profiles need no schema migration.
    for row in rows:
        try:
            receipt = json.loads(row['body'])
            model = _preview(receipt.get('model'), 36)
            proposition = _preview(receipt.get('proposition'), 40)
        except (ValueError, TypeError, AttributeError, RecursionError):
            model, proposition = '', ''
        yield dict(id=row['id'], created=row['created'], model=model, proposition=proposition)


def action(service, data):
    channel = data.get('channel')
    service.channel(channel)
    if data.get('action') == 'save':
        receipt = validated(data['receipt'])
        fields = dict(title='Observe · '+receipt['fixed_digest'][:12], mission=summary(receipt),
                      decisions='', constraints='', next_steps='')
        result = service.memory_create(channel, fields, observe_receipt=receipt)
        return {'id':result['capsule_id']}
    if data.get('action') not in ('list','get'):
        raise ValueError('Unknown receipt action.')
    with service._db() as db:
        db.execute('CREATE TABLE IF NOT EXISTS observe_receipts (capsule TEXT PRIMARY KEY, body TEXT NOT NULL)')
        query = ' FROM observe_receipts r JOIN m21_capsules c ON c.id=r.capsule WHERE c.channel=?'
        if data['action'] == 'list':
            rows = db.execute('SELECT c.id,c.created,r.body'+query+' ORDER BY c.created DESC,c.id DESC',(channel,))
            return {'items':list(_list_items(rows))}
        row = db.execute('SELECT r.body'+query+' AND c.id=?',(channel,data['id'])).fetchone()
        if not row:
            raise ValueError('Receipt unavailable in this Channel.')
        return json.loads(row['body'])
