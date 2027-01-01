"""Local Drop shelf. No network, filesystem paths or inference authority."""
import base64
import hashlib
import json
import time
import unicodedata
import uuid

MAX_BYTES = 8 * 1024**2
QUOTA = 256 * 1024**2


def _setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS drop_routes(
        channel TEXT, container TEXT, revision INTEGER, token TEXT,
        PRIMARY KEY(channel,container))""")
    db.execute("""CREATE TABLE IF NOT EXISTS drop_files(
        id TEXT PRIMARY KEY, channel TEXT, container TEXT, label TEXT, name TEXT,
        digest TEXT, size INTEGER, created REAL, content BLOB,
        UNIQUE(channel,container,name,digest))""")


def _destinations(db):
    result = []
    for row in db.execute('SELECT * FROM c6_channels ORDER BY created'):
        policy = json.loads(row['policy'])
        if policy['archived'] or policy['paused']:
            continue
        channel = row['id']
        title = '#' + json.loads(row['descriptor'])['name']
        folders = db.execute('SELECT id,title FROM m22_containers WHERE channel=? ORDER BY title', (channel,))
        for container, suffix in [('', ''), *((r[0], ' / '+r[1]) for r in folders)]:
            grant = db.execute('SELECT token FROM drop_routes WHERE channel=? AND container=? AND revision=?',
                               (channel, container, row['revision'])).fetchone()
            result.append(dict(channel=channel, container=container, label=title+suffix,
                               revision=row['revision'], token=grant[0] if grant else ''))
    return result


def _decode(data):
    name = data.get('name')
    if (not isinstance(name, str) or not name.strip() or name in ('.', '..')
            or len(name.encode()) > 255 or any(c in '/\\:' or unicodedata.category(c).startswith('C') for c in name)):
        raise ValueError('Choose a valid file name without paths or control characters.')
    encoded = data.get('content')
    if not isinstance(encoded, str):
        raise ValueError('Missing file data.')
    raw = base64.b64decode(encoded, validate=True)
    if not 0 < len(raw) <= MAX_BYTES:
        raise ValueError('Choose a nonempty file up to 8 MiB.')
    return name, raw, hashlib.sha256(raw).hexdigest()


def drop_action(service, data):
    action = data.get('action')
    if action == 'put':
        name, raw, digest = _decode(data)
    with service.lock, service._db() as db:
        db.execute('BEGIN IMMEDIATE')
        _setup(db)
        if action == 'list':
            files = db.execute('''SELECT id,channel,container,label,name,digest,size,created
                                  FROM drop_files ORDER BY created DESC''')
            return dict(routes=_destinations(db), files=[dict(r) for r in files])
        if action in ('get', 'delete', 'draft', 'capsule'):
            row = db.execute('SELECT * FROM drop_files WHERE id=?', (data.get('id'),)).fetchone()
            if not row:
                raise ValueError('File no longer on this shelf.')
            if action == 'delete':
                if data.get('confirmed') is not True:
                    raise ValueError('Confirm removal first.')
                db.execute('DELETE FROM drop_files WHERE id=?', (row['id'],))
                return {'removed': True}
            if hashlib.sha256(row['content']).hexdigest() != row['digest']:
                raise ValueError('File integrity check failed.')
            if action == 'get':
                return dict(name=row['name'], content=base64.b64encode(row['content']).decode())
            if not row['name'].lower().endswith(('.txt','.md','.csv','.json')) or row['size'] > 6000:
                raise ValueError('Only short UTF-8 text files can become notes or capsules.')
            text = row['content'].decode('utf-8-sig')
            title = row['name'][:80]
            db.commit()  # Existing channel and memory services own their transactions.
            if action == 'draft':
                note = service.new_note(row['channel'], text, title)
                return dict(channel=row['channel'], note=note['id'])
            fields = dict(title=title, mission=text, decisions='', constraints='', next_steps='')
            result = service.memory_create(row['channel'], fields, container_id=row['container'])
            return dict(capsule=result['capsule_id'])
        if action == 'reset' and data.get('confirmed') is True:
            db.execute('DELETE FROM drop_routes')
            return {'reset': True}
        dest = next((r for r in _destinations(db) if all(data.get(k) == r[k]
                     for k in ('channel','container','revision','label'))), None)
        if not dest or service.closed:
            raise ValueError('Destination unavailable or changed. Refresh and check permissions.')
        key = (dest['channel'], dest['container'])
        if action == 'approve' and data.get('confirmed') is True:
            token = uuid.uuid4().hex
            db.execute('INSERT OR REPLACE INTO drop_routes VALUES (?,?,?,?)', (*key, dest['revision'], token))
            return {'token': token}
        if not dest['token'] or dest['token'] != data.get('token'):
            raise ValueError('Approve this local destination before dropping files.')
        if action == 'revoke':
            db.execute('DELETE FROM drop_routes WHERE channel=? AND container=?', key)
            return {'revoked': True}
        if action != 'put':
            raise ValueError('Unknown or unconfirmed Drop action.')
        existing = db.execute('SELECT id FROM drop_files WHERE channel=? AND container=? AND name=? AND digest=?',
                              (*key, name, digest)).fetchone()
        if existing:
            return dict(id=existing[0], digest=digest, duplicate=True)
        count, used = db.execute('SELECT COUNT(*),COALESCE(SUM(size),0) FROM drop_files').fetchone()
        if count >= 1000 or used + len(raw) > QUOTA:
            raise ValueError('Shelf full (256 MiB or 1,000 files). Remove files to continue.')
        ident = uuid.uuid4().hex
        db.execute('INSERT INTO drop_files VALUES (?,?,?,?,?,?,?,?,?)',
                   (ident, *key, dest['label'], name, digest, len(raw), time.time(), raw))
        return dict(id=ident, digest=digest, duplicate=False)
