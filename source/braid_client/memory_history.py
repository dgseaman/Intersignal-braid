"""Append-only capsule revisions and recoverable deletion, held in the profile.

History checksums detect damaged records; they are not author signatures. The
active m21 tables remain the only source for context selection and portability.
"""
from __future__ import annotations

import base64
import hashlib
import json
import math
import time

from .channel_protocol import canonical, HEX32

SCHEMA = 'intersignal.braid.memory-revision.v1'
MAX_REVISION = 2147483647


def _digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def _identity(value):
    if not isinstance(value, str) or not HEX32.fullmatch(value):
        raise ValueError('Choose a saved memory capsule.')
    return value


def _revision(value):
    if type(value) is not int or not 1 <= value <= MAX_REVISION:
        raise ValueError('Choose a valid saved capsule revision.')
    return value


def _limit(value):
    if type(value) is not int or not 1 <= value <= 100:
        raise ValueError('Choose a history page size from 1 to 100.')
    return value


def active_snapshot(service, db, ident, *, deleted=False, revision=None, updated=None):
    row = db.execute('''SELECT c.*, COALESCE(m.container_id,'') AS container_id
        FROM m21_capsules c LEFT JOIN m22_capsule_containers m ON m.capsule_id=c.id
        WHERE c.id=?''', (ident,)).fetchone()
    if row is None:
        raise ValueError('Memory capsule not found.')
    capsule = service._memory_row(row)
    capsule.pop('included')  # Selection is live permission, never restored state.
    capsule['revision'] = capsule['revision'] if revision is None else revision
    capsule['updated'] = capsule['updated'] if updated is None else updated
    capsule['deleted'] = deleted
    return capsule


def _entry(row):
    from .memory_capsules import FIELDS, validate_fields
    try:
        capsule = json.loads(row['snapshot'])
        expected = {'id', 'channel', 'revision', *FIELDS, 'provenance', 'container_id', 'created', 'updated', 'deleted'}
        valid = (isinstance(capsule, dict) and set(capsule) == expected and
                 capsule['id'] == row['capsule_id'] and capsule['channel'] == row['channel'] and
                 type(capsule['revision']) is int and capsule['revision'] == row['revision'] and
                 type(capsule['deleted']) is bool and isinstance(capsule['provenance'], dict) and
                 isinstance(capsule['container_id'], str) and
                 (not capsule['container_id'] or HEX32.fullmatch(capsule['container_id'])) and
                 validate_fields({key: capsule[key] for key in FIELDS}) == {key: capsule[key] for key in FIELDS} and
                 _digest(capsule) == row['sha256'])
        _revision(capsule['revision'])
        source_revision = row['source_revision']
        if source_revision is not None:
            _revision(source_revision)
            if source_revision >= capsule['revision'] or row['operation'] != 'restore':
                valid = False
        elif row['operation'] == 'restore':
            valid = False
        if any(type(capsule[key]) not in (int, float) or not math.isfinite(capsule[key]) or capsule[key] < 0
               for key in ('created', 'updated')):
            valid = False
        if not valid:
            raise ValueError()
    except (TypeError, KeyError, ValueError, UnicodeError) as exc:
        raise ValueError('Saved capsule history failed its integrity check. Nothing was restored or overwritten.') from exc
    return {'revision': row['revision'], 'operation': row['operation'], 'recorded_at': row['recorded'],
            'source_revision': source_revision, 'sha256': row['sha256'], 'capsule': capsule}


def head_entry(db, ident):
    head = db.execute('SELECT * FROM m23_capsule_heads WHERE capsule_id=?', (ident,)).fetchone()
    if head is None:
        raise ValueError('Memory capsule history not found.')
    row = db.execute('SELECT * FROM m23_capsule_revisions WHERE capsule_id=? AND revision=?',
                     (ident, head['revision'])).fetchone()
    if row is None:
        raise ValueError('Saved capsule history is incomplete. Nothing was changed.')
    entry = _entry(row)
    if entry['capsule']['deleted'] != bool(head['deleted']) or head['channel'] != entry['capsule']['channel']:
        raise ValueError('Saved capsule history state is inconsistent. Nothing was changed.')
    return head, entry


def verify_active(service, db, ident):
    head, entry = head_entry(db, ident)
    if head['deleted'] or active_snapshot(service, db, ident) != entry['capsule']:
        raise ValueError('Current capsule differs from its saved history. Nothing was overwritten; restore a complete profile backup.')
    return head, entry


def append_snapshot(db, capsule, operation, *, source_revision=None):
    """Append exactly one version in the caller's mutation transaction."""
    _revision(capsule['revision'])
    previous = db.execute('SELECT revision,channel FROM m23_capsule_heads WHERE capsule_id=?', (capsule['id'],)).fetchone()
    if previous and (capsule['revision'] != previous['revision'] + 1 or capsule['channel'] != previous['channel']):
        raise ValueError('Capsule revision history changed. Reload before saving.')
    stamp = time.time()
    db.execute('INSERT INTO m23_capsule_revisions VALUES (?,?,?,?,?,?,?,?)',
               (capsule['id'], capsule['revision'], capsule['channel'], canonical(capsule).decode(),
                _digest(capsule), operation, stamp, source_revision))
    db.execute('''INSERT INTO m23_capsule_heads VALUES (?,?,?,?,?)
        ON CONFLICT(capsule_id) DO UPDATE SET revision=excluded.revision,deleted=excluded.deleted,updated=excluded.updated''',
        (capsule['id'], capsule['channel'], capsule['revision'], int(capsule['deleted']), capsule['updated']))


def record_active(service, db, ident, operation, *, source_revision=None):
    append_snapshot(db, active_snapshot(service, db, ident), operation, source_revision=source_revision)


def init_history(service):
    """Transactional and repeatable additive upgrade; no active rows are changed."""
    statements = [
        '''CREATE TABLE IF NOT EXISTS m23_capsule_revisions(
            capsule_id TEXT NOT NULL,revision INTEGER NOT NULL,channel TEXT NOT NULL,
            snapshot TEXT NOT NULL,sha256 TEXT NOT NULL,operation TEXT NOT NULL,
            recorded REAL NOT NULL,source_revision INTEGER,
            PRIMARY KEY(capsule_id,revision))''',
        '''CREATE TABLE IF NOT EXISTS m23_capsule_heads(
            capsule_id TEXT PRIMARY KEY,channel TEXT NOT NULL,revision INTEGER NOT NULL,
            deleted INTEGER NOT NULL,updated REAL NOT NULL)''',
        'CREATE INDEX IF NOT EXISTS m23_history_channel ON m23_capsule_heads(channel,deleted,updated,capsule_id)',
        '''CREATE TRIGGER IF NOT EXISTS m23_history_no_update BEFORE UPDATE ON m23_capsule_revisions
            BEGIN SELECT RAISE(ABORT,'Capsule revision history is immutable'); END''',
        '''CREATE TRIGGER IF NOT EXISTS m23_history_no_delete BEFORE DELETE ON m23_capsule_revisions
            BEGIN SELECT RAISE(ABORT,'Capsule revision history is immutable'); END''',
    ]
    with service.lock, service._db() as db:
        db.execute('BEGIN IMMEDIATE')
        for statement in statements:
            db.execute(statement)
        ids = [row[0] for row in db.execute('SELECT id FROM m21_capsules ORDER BY id')]
        for ident in ids:
            if db.execute('SELECT 1 FROM m23_capsule_heads WHERE capsule_id=?', (ident,)).fetchone() is None:
                capsule = active_snapshot(service, db, ident)
                # Validate before committing any migration records.
                from .memory_capsules import FIELDS, validate_fields
                if validate_fields({key: capsule[key] for key in FIELDS}) != {key: capsule[key] for key in FIELDS}:
                    raise ValueError('An existing capsule has invalid text. Restore a complete profile backup before upgrading.')
                append_snapshot(db, capsule, 'migrated_baseline')
            verify_active(service, db, ident)
        for row in db.execute('SELECT capsule_id FROM m23_capsule_heads WHERE deleted=0'):
            if db.execute('SELECT 1 FROM m21_capsules WHERE id=?', (row[0],)).fetchone() is None:
                raise ValueError('A saved capsule is missing from the active profile. Restore a complete profile backup.')


def history(service, ident, *, before=None, limit=50):
    ident = _identity(ident); limit = _limit(limit)
    if before is not None:
        _revision(before)
    with service.lock, service._db() as db:
        head, _ = head_entry(db, ident)
        if not head['deleted']:
            verify_active(service, db, ident)
        query = 'SELECT * FROM m23_capsule_revisions WHERE capsule_id=?'
        args = [ident]
        if before is not None:
            query += ' AND revision<?'; args.append(before)
        rows = db.execute(query + ' ORDER BY revision DESC LIMIT ?', (*args, limit + 1)).fetchall()
        total, first = db.execute('SELECT COUNT(*),MIN(revision) FROM m23_capsule_revisions WHERE capsule_id=?', (ident,)).fetchone()
    more = len(rows) > limit; rows = rows[:limit]
    return {'capsule_id': ident, 'channel_id': head['channel'], 'current_revision': head['revision'],
            'deleted': bool(head['deleted']), 'history_start_revision': first,
            'revisions': [_entry(row) for row in rows],
            'pagination': {'has_more': more, 'next_before': rows[-1]['revision'] if more else None,
                           'total': total, 'limit': limit}}


def revision(service, ident, number):
    ident = _identity(ident); number = _revision(number)
    with service.lock, service._db() as db:
        head, _ = head_entry(db, ident)
        row = db.execute('SELECT * FROM m23_capsule_revisions WHERE capsule_id=? AND revision=?', (ident, number)).fetchone()
        if row is None:
            raise ValueError('This capsule revision is not preserved. Versions lost before upgrade cannot be reconstructed.')
        entry = _entry(row)
    return {**entry, 'capsule_id': ident, 'channel_id': head['channel'], 'current_revision': head['revision'], 'deleted': bool(head['deleted'])}


def _trash_cursor(row):
    return base64.urlsafe_b64encode(canonical({'id': row['capsule_id'], 'revision': row['revision'],
                                             'updated': row['updated']})).decode().rstrip('=')


def trash(service, channel, *, before=None, limit=50):
    service.channel(channel); limit = _limit(limit)
    with service.lock, service._db() as db:
        args = [channel]; query = 'SELECT * FROM m23_capsule_heads WHERE channel=? AND deleted=1'
        if before is not None:
            try:
                if not isinstance(before, str) or len(before) > 1024:
                    raise ValueError()
                cursor = json.loads(base64.b64decode(before + '=' * (-len(before) % 4), altchars=b'-_', validate=True))
                if not isinstance(cursor, dict) or set(cursor) != {'id', 'revision', 'updated'}:
                    raise ValueError()
                _identity(cursor['id']); _revision(cursor['revision'])
                if type(cursor['updated']) not in (int, float) or not math.isfinite(cursor['updated']):
                    raise ValueError()
                anchor = db.execute('SELECT * FROM m23_capsule_heads WHERE capsule_id=? AND channel=? AND deleted=1', (cursor['id'], channel)).fetchone()
                if not anchor or anchor['revision'] != cursor['revision'] or anchor['updated'] != cursor['updated']:
                    raise ValueError()
            except (TypeError, KeyError, ValueError, UnicodeError) as exc:
                raise ValueError('Deleted-memory page changed or its cursor is invalid. Reload deleted capsules.') from exc
            query += ' AND (updated<? OR (updated=? AND capsule_id<?))'
            args.extend((cursor['updated'], cursor['updated'], cursor['id']))
        total = db.execute('SELECT COUNT(*) FROM m23_capsule_heads WHERE channel=? AND deleted=1', (channel,)).fetchone()[0]
        rows = db.execute(query + ' ORDER BY updated DESC,capsule_id DESC LIMIT ?', (*args, limit + 1)).fetchall()
        more = len(rows) > limit; rows = rows[:limit]
        capsules = []
        for row in rows:
            _, entry = head_entry(db, row['capsule_id'])
            capsules.append({**entry['capsule'], 'current_revision': row['revision'], 'deleted_at': row['updated']})
    return {'channel_id': channel, 'capsules': capsules,
            'pagination': {'has_more': more, 'next_before': _trash_cursor(rows[-1]) if more else None,
                           'total': total, 'limit': limit}}


def restore(service, ident, source_revision, expected_revision, *, confirmed=False, container_id=None):
    from .memory_capsules import MAX_CAPSULES, FIELDS, validate_fields
    ident = _identity(ident); source_revision = _revision(source_revision); expected_revision = _revision(expected_revision)
    if confirmed is not True:
        raise ValueError('Confirm restoration of this exact saved capsule revision. It will start excluded from chat.')
    with service.lock, service._db() as db:
        db.execute('BEGIN IMMEDIATE')
        head, current = head_entry(db, ident)
        if head['revision'] != expected_revision:
            raise ValueError('This capsule changed. Reload its history before restoring; nothing was overwritten.')
        service._memory_writable(head['channel'])
        if not head['deleted']:
            verify_active(service, db, ident)
        row = db.execute('SELECT * FROM m23_capsule_revisions WHERE capsule_id=? AND revision=?', (ident, source_revision)).fetchone()
        if row is None:
            raise ValueError('This capsule revision is not preserved. Nothing was restored.')
        source = _entry(row)['capsule']
        fields = validate_fields({key: source[key] for key in FIELDS})
        destination = source['container_id'] if container_id is None else container_id
        fallback = False
        if container_id is None and destination and not db.execute('SELECT 1 FROM m22_containers WHERE id=? AND channel=?', (destination, head['channel'])).fetchone():
            destination, fallback = '', True
        service._container_destination(db, head['channel'], destination, excluding=ident)
        if head['deleted'] and db.execute('SELECT COUNT(*) FROM m21_capsules').fetchone()[0] >= MAX_CAPSULES:
            raise ValueError('The 1,000-capsule limit has been reached. Nothing was restored.')
        number, stamp = head['revision'] + 1, time.time(); _revision(number)
        old_container = '' if head['deleted'] else current['capsule']['container_id']
        if head['deleted']:
            db.execute('INSERT INTO m21_capsules VALUES (?,?,?,?,?,0,?,?)',
                       (ident, head['channel'], number, canonical(fields).decode(), canonical(source['provenance']).decode(), source['created'], stamp))
        else:
            db.execute('UPDATE m21_capsules SET revision=?,fields=?,provenance=?,included=0,updated=? WHERE id=?',
                       (number, canonical(fields).decode(), canonical(source['provenance']).decode(), stamp, ident))
        db.execute('DELETE FROM m22_capsule_containers WHERE capsule_id=?', (ident,))
        if destination:
            db.execute('INSERT INTO m22_capsule_containers VALUES (?,?)', (ident, destination))
        for affected in {old_container, destination} - {''}:
            service._container_bump(db, affected)
        record_active(service, db, ident, 'restore', source_revision=source_revision)
        service._memory_bump(db, head['channel'])
    return {**service.memory_list(head['channel']), 'capsule_id': ident,
            'restored_from_revision': source_revision, 'restored_revision': number,
            'container_fallback': fallback,
            'warning': 'The historical container no longer exists. Restored to Unfiled; inclusion is off.' if fallback else 'Restored as a new revision; inclusion is off.'}
