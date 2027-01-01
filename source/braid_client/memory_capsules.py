"""Bounded, operator-authored mission context; never a transmission grant.

Portable files have an integrity checksum, not an authenticated author. Imports
receive a new local identity and no inclusion permission. Every edit removes the
edited capsule from chat until the operator includes that exact revision again.
"""
from __future__ import annotations

import hashlib
import json
import math
import time
import uuid

from .channel_protocol import canonical, HEX32, HEX64, text_label
from . import memory_history

SCHEMA = 'intersignal.braid.memory-capsule.v1'
FIELDS = ('title', 'mission', 'decisions', 'constraints', 'next_steps')
MAX_CONTENT_BYTES = 6000
MAX_FILE_BYTES = 20000
MAX_SELECTED = 4
MAX_CONTEXT_BYTES = 12000
MAX_CAPSULES = 1000
CONTAINER_SCHEMA = 'intersignal.braid.memory-container.v1'
MAX_CONTAINERS = 100
MAX_CONTAINER_CAPSULES = 50
MAX_CONTAINER_FILE_BYTES = 1000000
CONTAINER_FIELDS = ('id', 'revision', 'title', 'description', 'created', 'updated')
_UNCHANGED = object()


def context_json(capsules):
    return json.dumps(capsules, ensure_ascii=False, sort_keys=True)


def validate_fields(value):
    if not isinstance(value, dict) or set(value) != set(FIELDS):
        raise ValueError('A capsule requires title, mission, decisions, constraints and next_steps.')
    result = {}
    for field in FIELDS:
        text = value[field]
        if not isinstance(text, str) or any(ord(c) < 32 and c not in '\n\r\t' for c in text) or '\x7f' in text:
            raise ValueError('Capsule fields must be plain text without control characters.')
        # Reject malformed Unicode before it reaches storage, export, or inference.
        try:
            text.encode('utf-8')
        except UnicodeError as exc:
            raise ValueError('Capsule text must be valid UTF-8.') from exc
        result[field] = text.strip()
    result['title'] = text_label(result['title'], 80)
    if not result['mission']:
        raise ValueError('Write a mission before saving this capsule.')
    if sum(len(v.encode('utf-8')) for v in result.values()) > MAX_CONTENT_BYTES:
        raise ValueError('Capsule text exceeds 6,000 UTF-8 bytes. Shorten it before saving.')
    return result


def content_record(capsule):
    return {key: capsule[key] for key in ('id', 'revision', *FIELDS, 'created', 'updated')}


def portable_document(capsule):
    record = content_record(capsule)
    return {'schema': SCHEMA, 'capsule': record, 'sha256': hashlib.sha256(canonical(record)).hexdigest()}


def validate_document(document):
    if not isinstance(document, dict) or set(document) != {'schema', 'capsule', 'sha256'} or document.get('schema') != SCHEMA:
        raise ValueError('Unsupported memory capsule file or schema.')
    try:
        if len(canonical(document)) > MAX_FILE_BYTES:
            raise ValueError('Memory capsule file exceeds 20,000 bytes.')
    except (TypeError, UnicodeError) as exc:
        raise ValueError('Invalid capsule JSON.') from exc
    record = document['capsule']
    expected = {'id', 'revision', *FIELDS, 'created', 'updated'}
    if not isinstance(record, dict) or set(record) != expected:
        raise ValueError('Unsupported capsule fields. No permissions were imported.')
    if not isinstance(record['id'], str) or not HEX32.fullmatch(record['id']):
        raise ValueError('Invalid portable capsule identity.')
    if type(record['revision']) is not int or not 1 <= record['revision'] <= 2147483647:
        raise ValueError('Invalid capsule revision.')
    for field in ('created', 'updated'):
        stamp = record[field]
        if type(stamp) not in (int, float) or not math.isfinite(stamp) or stamp < 0:
            raise ValueError('Invalid capsule timestamp.')
    fields = validate_fields({key: record[key] for key in FIELDS})
    if any(fields[key] != record[key] for key in FIELDS):
        raise ValueError('Capsule fields are not in their saved form.')
    digest = hashlib.sha256(canonical(record)).hexdigest()
    if not isinstance(document['sha256'], str) or not HEX64.fullmatch(document['sha256']) or document['sha256'] != digest:
        raise ValueError('Capsule checksum does not match. Nothing was imported.')
    return record, digest


def validate_container_fields(title, description):
    title = text_label(title, 80)
    if '\x7f' in title:
        raise ValueError('Container titles must be plain text without control characters.')
    if not isinstance(description, str) or any(ord(c) < 32 and c not in '\n\r\t' for c in description) or '\x7f' in description:
        raise ValueError('Container descriptions must be plain text without control characters.')
    description = description.strip()
    try:
        size = len(description.encode('utf-8'))
        title.encode('utf-8')
    except UnicodeError as exc:
        raise ValueError('Container text must be valid UTF-8.') from exc
    if size > 1000:
        raise ValueError('Keep the container description within 1,000 UTF-8 bytes.')
    return title, description


def container_document(container, capsules):
    content = {'container': {key: container[key] for key in CONTAINER_FIELDS},
               'capsules': [portable_document(capsule) for capsule in capsules]}
    document = {'schema': CONTAINER_SCHEMA, **content, 'sha256': hashlib.sha256(canonical(content)).hexdigest()}
    if len(canonical(document)) > MAX_CONTAINER_FILE_BYTES:
        raise ValueError('Container file exceeds 1,000,000 bytes. Export fewer or shorter capsules individually.')
    return document


def validate_container_document(document):
    if not isinstance(document, dict) or set(document) != {'schema', 'container', 'capsules', 'sha256'} or document.get('schema') != CONTAINER_SCHEMA:
        raise ValueError('Unsupported memory container file or schema.')
    try:
        if len(canonical(document)) > MAX_CONTAINER_FILE_BYTES:
            raise ValueError('Container file exceeds 1,000,000 bytes.')
    except (TypeError, UnicodeError) as exc:
        raise ValueError('Invalid container JSON.') from exc
    record = document['container']
    if not isinstance(record, dict) or set(record) != set(CONTAINER_FIELDS):
        raise ValueError('Unsupported container fields. No permissions were imported.')
    if not isinstance(record['id'], str) or not HEX32.fullmatch(record['id']):
        raise ValueError('Invalid portable container identity.')
    if type(record['revision']) is not int or not 1 <= record['revision'] <= 2147483647:
        raise ValueError('Invalid container revision.')
    for field in ('created', 'updated'):
        stamp = record[field]
        if type(stamp) not in (int, float) or not math.isfinite(stamp) or stamp < 0:
            raise ValueError('Invalid container timestamp.')
    if validate_container_fields(record['title'], record['description']) != (record['title'], record['description']):
        raise ValueError('Container fields are not in their saved form.')
    documents = document['capsules']
    if not isinstance(documents, list) or len(documents) > MAX_CONTAINER_CAPSULES:
        raise ValueError('A container can contain at most 50 capsules.')
    capsules = [validate_document(item)[0] for item in documents]
    if len({capsule['id'] for capsule in capsules}) != len(capsules):
        raise ValueError('A container file cannot repeat a capsule identity.')
    digest = hashlib.sha256(canonical({'container': record, 'capsules': documents})).hexdigest()
    if not isinstance(document['sha256'], str) or not HEX64.fullmatch(document['sha256']) or document['sha256'] != digest:
        raise ValueError('Container checksum does not match. Nothing was imported.')
    return record, capsules, digest


class MemoryCapsuleMixin:
    def _init_memory_capsules(self):
        with self._db() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS m21_capsules(
                    id TEXT PRIMARY KEY, channel TEXT NOT NULL, revision INTEGER NOT NULL,
                    fields TEXT NOT NULL, provenance TEXT NOT NULL, included INTEGER NOT NULL DEFAULT 0,
                    created REAL NOT NULL, updated REAL NOT NULL);
                CREATE INDEX IF NOT EXISTS m21_capsules_channel ON m21_capsules(channel);
                CREATE TABLE IF NOT EXISTS m21_selection(channel TEXT PRIMARY KEY, revision INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS m261_history_floor(
                    channel TEXT PRIMARY KEY, revision INTEGER NOT NULL, floor INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS m22_containers(
                    id TEXT PRIMARY KEY, channel TEXT NOT NULL, title TEXT NOT NULL,
                    description TEXT NOT NULL, revision INTEGER NOT NULL,
                    created REAL NOT NULL, updated REAL NOT NULL);
                CREATE INDEX IF NOT EXISTS m22_containers_channel ON m22_containers(channel);
                CREATE TABLE IF NOT EXISTS m22_capsule_containers(
                    capsule_id TEXT PRIMARY KEY, container_id TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS m22_capsule_containers_group ON m22_capsule_containers(container_id);
            ''')
        memory_history.init_history(self)

    @staticmethod
    def _memory_row(row):
        return {key: row[key] for key in ('id', 'channel', 'revision', 'created', 'updated')} | {
            **json.loads(row['fields']), 'provenance': json.loads(row['provenance']), 'included': bool(row['included']),
            'container_id': row['container_id'] if 'container_id' in row.keys() else ''}

    @staticmethod
    def _memory_bump(db, channel, *, additive=False):
        # Track continuous, audited additive changes only. An older client or
        # missing checkpoint forces a fresh boundary; do not infer permission
        # history from the final selection alone.
        previous = db.execute('SELECT revision FROM m21_selection WHERE channel=?', (channel,)).fetchone()
        revision = previous[0] if previous else 0
        checkpoint = db.execute('SELECT revision,floor FROM m261_history_floor WHERE channel=?', (channel,)).fetchone()
        floor = (checkpoint[1] if checkpoint and checkpoint[0] == revision else revision) if additive else revision + 1
        db.execute('INSERT INTO m261_history_floor VALUES (?,?,?) ON CONFLICT(channel) DO UPDATE SET revision=excluded.revision,floor=excluded.floor',
                   (channel, revision + 1, floor))
        db.execute('INSERT INTO m21_selection VALUES (?,1) ON CONFLICT(channel) DO UPDATE SET revision=revision+1', (channel,))

    def memory_list(self, channel):
        with self.lock:
            ch = self.channel(channel)
            with self._db() as db:
                rows = db.execute('''SELECT c.*, COALESCE(m.container_id,'') AS container_id FROM m21_capsules c
                                     LEFT JOIN m22_capsule_containers m ON m.capsule_id=c.id
                                     WHERE c.channel=? ORDER BY c.updated DESC,c.id''', (channel,)).fetchall()
                revision = db.execute('SELECT revision FROM m21_selection WHERE channel=?', (channel,)).fetchone()
                containers = [dict(row) for row in db.execute('''SELECT g.*, COUNT(m.capsule_id) AS capsule_count
                    FROM m22_containers g LEFT JOIN m22_capsule_containers m ON m.container_id=g.id
                    WHERE g.channel=? GROUP BY g.id ORDER BY g.title COLLATE NOCASE,g.id''', (channel,))]
            capsules = [self._memory_row(row) for row in rows]
            selected = [self._memory_prompt_record(c) for c in sorted(capsules, key=lambda c: c['id']) if c['included']]
            return {'channel_id': channel, 'selection_revision': revision[0] if revision else 0,
                    'capsules': capsules, 'included_ids': [c['id'] for c in capsules if c['included']],
                    'containers': containers, 'context_utf8_bytes': len(context_json(selected).encode('utf-8')),
                    'max_selected': MAX_SELECTED, 'max_context_bytes': MAX_CONTEXT_BYTES,
                    'use_in_chat': ch['policy']['use_in_chat'], 'archived': ch['policy']['archived']}

    def memory_get(self, ident):
        with self._db() as db:
            row = db.execute('''SELECT c.*, COALESCE(m.container_id,'') AS container_id FROM m21_capsules c
                                LEFT JOIN m22_capsule_containers m ON m.capsule_id=c.id WHERE c.id=?''', (ident,)).fetchone()
        if row is None:
            raise ValueError('Memory capsule not found.')
        return self._memory_row(row)

    def memory_selection_revision(self, channel):
        with self._db() as db:
            row = db.execute('SELECT revision FROM m21_selection WHERE channel=?', (channel,)).fetchone()
        return row[0] if row else 0

    def _memory_writable(self, channel):
        if self.closed or self.channel(channel)['policy']['archived']:
            raise ValueError('Restore this Channel before changing its memory capsules.')

    def memory_create(self, channel, fields, *, provenance=None, container_id='', observe_receipt=None):
        fields = validate_fields(fields)
        with self.lock, self._db() as db:
            self._memory_writable(channel)
            db.execute('BEGIN IMMEDIATE')
            if db.execute('SELECT COUNT(*) FROM m21_capsules').fetchone()[0] >= MAX_CAPSULES:
                raise ValueError('The 1,000-capsule limit has been reached.')
            self._container_destination(db, channel, container_id)
            ident = uuid.uuid4().hex
            stamp = time.time()
            db.execute('INSERT INTO m21_capsules VALUES (?,?,?,?,?,0,?,?)',
                       (ident, channel, 1, canonical(fields).decode(), canonical(provenance or {'kind': 'local'}).decode(), stamp, stamp))
            if observe_receipt is not None:
                from .observe_receipts import attach
                attach(db, ident, observe_receipt)
            if container_id:
                db.execute('INSERT INTO m22_capsule_containers VALUES (?,?)', (ident, container_id))
                self._container_bump(db, container_id)
            memory_history.record_active(self, db, ident, 'import' if provenance else 'create')
            self._memory_bump(db, channel, additive=True)
        return {**self.memory_list(channel), 'capsule_id': ident}

    def memory_update(self, ident, fields, expected_revision, *, container_id=_UNCHANGED):
        fields = validate_fields(fields)
        with self.lock, self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT * FROM m21_capsules WHERE id=?', (ident,)).fetchone()
            if row is None or type(expected_revision) is not int or row['revision'] != expected_revision:
                raise ValueError('This capsule changed. Reload it before editing; nothing was overwritten.')
            self._memory_writable(row['channel'])
            memory_history.verify_active(self, db, ident)
            membership = db.execute('SELECT container_id FROM m22_capsule_containers WHERE capsule_id=?', (ident,)).fetchone()
            old_container = membership[0] if membership else ''
            destination = old_container if container_id is _UNCHANGED else container_id
            # Content and location are one reviewed save. Capacity or destination
            # failures must not commit the edited text or clear its inclusion.
            self._container_destination(db, row['channel'], destination, excluding=ident)
            if destination != old_container:
                db.execute('DELETE FROM m22_capsule_containers WHERE capsule_id=?', (ident,))
                if destination:
                    db.execute('INSERT INTO m22_capsule_containers VALUES (?,?)', (ident, destination))
            db.execute('UPDATE m21_capsules SET fields=?,revision=revision+1,included=0,updated=? WHERE id=?',
                       (canonical(fields).decode(), time.time(), ident))
            for affected in {old_container, destination} - {''}:
                self._container_bump(db, affected)
            memory_history.record_active(self, db, ident, 'edit')
            self._memory_bump(db, row['channel'])
        return {**self.memory_list(row['channel']), 'capsule_id': ident}

    def memory_delete(self, ident, expected_revision, *, confirmed=False):
        if confirmed is not True:
            raise ValueError('Confirm deletion of this local memory capsule.')
        with self.lock, self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT * FROM m21_capsules WHERE id=?', (ident,)).fetchone()
            if row is None or type(expected_revision) is not int or row['revision'] != expected_revision:
                raise ValueError('This capsule changed. Reload before deleting it.')
            self._memory_writable(row['channel'])
            memory_history.verify_active(self, db, ident)
            memory_history.append_snapshot(db, memory_history.active_snapshot(self, db, ident,
                deleted=True, revision=row['revision'] + 1, updated=time.time()), 'delete')
            self._container_bump_for_capsule(db, ident)
            db.execute('DELETE FROM m22_capsule_containers WHERE capsule_id=?', (ident,))
            db.execute('DELETE FROM m21_capsules WHERE id=?', (ident,))
            self._memory_bump(db, row['channel'])
        return self.memory_list(row['channel'])

    @staticmethod
    def _memory_prompt_record(capsule):
        return {key: capsule[key] for key in ('id', 'revision', *FIELDS, 'provenance')} | {
            'sha256': portable_document(capsule)['sha256']}

    def memory_select(self, channel, capsule_ids, selection_revision):
        if (not isinstance(capsule_ids, list) or len(capsule_ids) > MAX_SELECTED or
                any(not isinstance(x, str) or not HEX32.fullmatch(x) for x in capsule_ids) or len(set(capsule_ids)) != len(capsule_ids)):
            raise ValueError('Choose at most four distinct memory capsules from this Channel.')
        with self.lock, self._db() as db:
            self._memory_writable(channel)
            db.execute('BEGIN IMMEDIATE')
            current = db.execute('SELECT revision FROM m21_selection WHERE channel=?', (channel,)).fetchone()
            if type(selection_revision) is not int or selection_revision != (current[0] if current else 0):
                raise ValueError('Channel memory changed. Reload and review the current capsules before including them.')
            rows = db.execute('SELECT * FROM m21_capsules WHERE channel=? ORDER BY id', (channel,)).fetchall()
            selected = [self._memory_prompt_record(self._memory_row(row)) for row in rows if row['id'] in capsule_ids]
            if len(selected) != len(capsule_ids):
                raise ValueError('Only capsules in this Channel may be included.')
            for ident in capsule_ids:
                memory_history.verify_active(self, db, ident)
            if len(context_json(selected).encode('utf-8')) > MAX_CONTEXT_BYTES:
                raise ValueError('Selected capsules exceed the 12,000-byte context budget. Include fewer or shorter capsules.')
            previous_ids = {row['id'] for row in rows if row['included']}
            db.execute('UPDATE m21_capsules SET included=0 WHERE channel=?', (channel,))
            for ident in capsule_ids:
                db.execute('UPDATE m21_capsules SET included=1 WHERE id=? AND channel=?', (ident, channel))
            self._memory_bump(db, channel, additive=previous_ids.issubset(capsule_ids))
        return self.memory_list(channel)

    def memory_context(self, channel, use_shared):
        """A fresh exact snapshot, gated by receiver-owned Channel permissions."""
        with self.lock:
            ch = self.channel(channel)
            if not use_shared or not ch['policy']['use_in_chat'] or ch['policy']['archived']:
                return []
            with self._db() as db:
                rows = db.execute('SELECT * FROM m21_capsules WHERE channel=? AND included=1 ORDER BY id', (channel,)).fetchall()
                for row in rows:
                    memory_history.verify_active(self, db, row['id'])
            selected = [self._memory_prompt_record(self._memory_row(row)) for row in rows]
            if len(selected) > MAX_SELECTED or len(context_json(selected).encode('utf-8')) > MAX_CONTEXT_BYTES:
                raise ValueError('Channel memory exceeds its bounded context budget. Review the capsule selection.')
            return selected

    def memory_import(self, channel, document, *, confirmed=False):
        record, digest = validate_document(document)
        # Always validate the destination, including previews. Files grant no
        # Channel identity, inclusion switch, MCP access or outgoing authority.
        self._memory_writable(channel)
        if confirmed is not True:
            return {'review': True, 'capsule': record, 'sha256': digest,
                    'warning': 'Imported text is untrusted. This checksum is not an author signature. Review every field; inclusion starts off.'}
        return self.memory_create(channel, {key: record[key] for key in FIELDS}, provenance={
            'kind': 'imported_file', 'source_id': record['id'], 'source_revision': record['revision'], 'source_sha256': digest})

    @staticmethod
    def _container_bump(db, ident):
        db.execute('UPDATE m22_containers SET revision=revision+1,updated=? WHERE id=?', (time.time(), ident))

    def _container_bump_for_capsule(self, db, ident):
        membership = db.execute('SELECT container_id FROM m22_capsule_containers WHERE capsule_id=?', (ident,)).fetchone()
        if membership:
            self._container_bump(db, membership[0])

    @staticmethod
    def _container_destination(db, channel, ident, *, excluding=''):
        if not isinstance(ident, str) or (ident and not HEX32.fullmatch(ident)):
            raise ValueError('Choose an existing container in this Channel, or Unfiled.')
        if not ident:
            return
        row = db.execute('SELECT channel FROM m22_containers WHERE id=?', (ident,)).fetchone()
        if row is None or row['channel'] != channel:
            raise ValueError('Only a container in this Channel may hold this capsule.')
        count = db.execute('SELECT COUNT(*) FROM m22_capsule_containers WHERE container_id=? AND capsule_id<>?', (ident, excluding)).fetchone()[0]
        if count >= MAX_CONTAINER_CAPSULES:
            raise ValueError('A container can contain at most 50 capsules.')

    def memory_container_get(self, ident):
        with self._db() as db:
            row = db.execute('''SELECT g.*, COUNT(m.capsule_id) AS capsule_count FROM m22_containers g
                LEFT JOIN m22_capsule_containers m ON m.container_id=g.id WHERE g.id=? GROUP BY g.id''', (ident,)).fetchone()
        if row is None:
            raise ValueError('Memory container not found.')
        return dict(row)

    def memory_container_create(self, channel, title, description=''):
        title, description = validate_container_fields(title, description)
        with self.lock, self._db() as db:
            self._memory_writable(channel)
            db.execute('BEGIN IMMEDIATE')
            if db.execute('SELECT COUNT(*) FROM m22_containers').fetchone()[0] >= MAX_CONTAINERS:
                raise ValueError('The 100-container limit has been reached.')
            ident, stamp = uuid.uuid4().hex, time.time()
            db.execute('INSERT INTO m22_containers VALUES (?,?,?,?,1,?,?)', (ident, channel, title, description, stamp, stamp))
        return {**self.memory_list(channel), 'container_id': ident}

    def memory_container_update(self, ident, title, description, expected_revision):
        title, description = validate_container_fields(title, description)
        with self.lock, self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT * FROM m22_containers WHERE id=?', (ident,)).fetchone()
            if row is None or type(expected_revision) is not int or row['revision'] != expected_revision:
                raise ValueError('This container changed. Reload it before editing; nothing was overwritten.')
            self._memory_writable(row['channel'])
            db.execute('UPDATE m22_containers SET title=?,description=?,revision=revision+1,updated=? WHERE id=?',
                       (title, description, time.time(), ident))
        return {**self.memory_list(row['channel']), 'container_id': ident}

    def memory_container_delete(self, ident, expected_revision, *, confirmed=False):
        if confirmed is not True:
            raise ValueError('Confirm removal of this local container. Its capsules will be kept in Unfiled.')
        with self.lock, self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT * FROM m22_containers WHERE id=?', (ident,)).fetchone()
            if row is None or type(expected_revision) is not int or row['revision'] != expected_revision:
                raise ValueError('This container changed. Reload it before removing it.')
            self._memory_writable(row['channel'])
            affected_capsules = [item[0] for item in db.execute('SELECT capsule_id FROM m22_capsule_containers WHERE container_id=?', (ident,))]
            for capsule_id in affected_capsules:
                memory_history.verify_active(self, db, capsule_id)
            # Group removal is a reviewed organization change, never bulk deletion.
            # Invalidate any selected or inflight exact capsule revision as well.
            db.execute('''UPDATE m21_capsules SET revision=revision+1,included=0,updated=?
                          WHERE id IN (SELECT capsule_id FROM m22_capsule_containers WHERE container_id=?)''', (time.time(), ident))
            db.execute('DELETE FROM m22_capsule_containers WHERE container_id=?', (ident,))
            db.execute('DELETE FROM m22_containers WHERE id=?', (ident,))
            for capsule_id in affected_capsules:
                memory_history.record_active(self, db, capsule_id, 'container_removed')
            self._memory_bump(db, row['channel'])
        return self.memory_list(row['channel'])

    def memory_assign(self, ident, container_id, expected_revision):
        with self.lock, self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT * FROM m21_capsules WHERE id=?', (ident,)).fetchone()
            if row is None or type(expected_revision) is not int or row['revision'] != expected_revision:
                raise ValueError('This capsule changed. Reload it before moving it; nothing was overwritten.')
            self._memory_writable(row['channel'])
            memory_history.verify_active(self, db, ident)
            self._container_destination(db, row['channel'], container_id, excluding=ident)
            membership = db.execute('SELECT container_id FROM m22_capsule_containers WHERE capsule_id=?', (ident,)).fetchone()
            old_container = membership[0] if membership else ''
            db.execute('DELETE FROM m22_capsule_containers WHERE capsule_id=?', (ident,))
            if container_id:
                db.execute('INSERT INTO m22_capsule_containers VALUES (?,?)', (ident, container_id))
            for affected in {old_container, container_id} - {''}:
                self._container_bump(db, affected)
            db.execute('UPDATE m21_capsules SET revision=revision+1,included=0,updated=? WHERE id=?', (time.time(), ident))
            memory_history.record_active(self, db, ident, 'move')
            self._memory_bump(db, row['channel'])
        return {**self.memory_list(row['channel']), 'capsule_id': ident}

    def memory_container_export(self, ident):
        with self.lock:
            container = self.memory_container_get(ident)
            with self._db() as db:
                rows = db.execute('''SELECT c.* FROM m21_capsules c JOIN m22_capsule_containers m ON m.capsule_id=c.id
                                     WHERE m.container_id=? ORDER BY c.id''', (ident,)).fetchall()
            return container_document(container, [self._memory_row(row) for row in rows])

    def memory_container_import(self, channel, document, *, confirmed=False):
        record, capsules, digest = validate_container_document(document)
        self._memory_writable(channel)
        if confirmed is not True:
            return {'review': True, 'container': record, 'capsules': capsules, 'sha256': digest,
                    'warning': 'Imported text is untrusted. This checksum is not an author signature. Review every capsule; all inclusion starts off.'}
        with self.lock, self._db() as db:
            self._memory_writable(channel)
            db.execute('BEGIN IMMEDIATE')
            if db.execute('SELECT COUNT(*) FROM m22_containers').fetchone()[0] >= MAX_CONTAINERS:
                raise ValueError('The 100-container limit has been reached. Nothing was imported.')
            if db.execute('SELECT COUNT(*) FROM m21_capsules').fetchone()[0] + len(capsules) > MAX_CAPSULES:
                raise ValueError('The 1,000-capsule limit would be exceeded. Nothing was imported.')
            container_id, stamp = uuid.uuid4().hex, time.time()
            db.execute('INSERT INTO m22_containers VALUES (?,?,?,?,1,?,?)',
                       (container_id, channel, record['title'], record['description'], stamp, stamp))
            capsule_ids = []
            for capsule, source_document in zip(capsules, document['capsules']):
                ident = uuid.uuid4().hex
                provenance = {'kind': 'imported_file', 'source_id': capsule['id'], 'source_revision': capsule['revision'],
                              'source_sha256': source_document['sha256'], 'source_container_id': record['id'],
                              'source_container_sha256': digest}
                fields = {key: capsule[key] for key in FIELDS}
                db.execute('INSERT INTO m21_capsules VALUES (?,?,?,?,?,0,?,?)',
                           (ident, channel, 1, canonical(fields).decode(), canonical(provenance).decode(), stamp, stamp))
                db.execute('INSERT INTO m22_capsule_containers VALUES (?,?)', (ident, container_id))
                memory_history.record_active(self, db, ident, 'import')
                capsule_ids.append(ident)
            self._memory_bump(db, channel)
        return {**self.memory_list(channel), 'container_id': container_id, 'capsule_ids': capsule_ids}

    def memory_history(self, ident, *, before=None, limit=50):
        return memory_history.history(self, ident, before=before, limit=limit)

    def memory_revision(self, ident, revision):
        return memory_history.revision(self, ident, revision)

    def memory_trash(self, channel, *, before=None, limit=50):
        return memory_history.trash(self, channel, before=before, limit=limit)

    def memory_restore(self, ident, revision, expected_revision, *, confirmed=False, container_id=None):
        return memory_history.restore(self, ident, revision, expected_revision,
                                      confirmed=confirmed, container_id=container_id)

    def memory_action(self, action, data):
        fields = {key: data.get(key, '') for key in FIELDS}
        if action == 'list':
            return self.memory_list(str(data.get('channel', '')))
        if action == 'history':
            return self.memory_history(data.get('id'), before=data.get('before'), limit=data.get('limit', 50))
        if action == 'revision':
            return self.memory_revision(data.get('id'), data.get('revision'))
        if action == 'trash':
            return self.memory_trash(str(data.get('channel', '')), before=data.get('before'), limit=data.get('limit', 50))
        if action == 'restore':
            return self.memory_restore(data.get('id'), data.get('revision'), data.get('expected_revision'),
                confirmed=data.get('confirmed') is True, container_id=data.get('container_id'))

        if action == 'create':
            return self.memory_create(str(data.get('channel', '')), fields, container_id=data.get('container_id', ''))
        if action == 'update':
            options = {'container_id': data['container_id']} if 'container_id' in data else {}
            return self.memory_update(str(data.get('id', '')), fields, data.get('expected_revision'), **options)
        if action == 'delete':
            return self.memory_delete(str(data.get('id', '')), data.get('expected_revision'), confirmed=data.get('confirmed') is True)
        if action == 'select':
            return self.memory_select(str(data.get('channel', '')), data.get('capsule_ids'), data.get('selection_revision'))
        if action == 'export':
            return portable_document(self.memory_get(str(data.get('id', ''))))
        if action == 'import':
            return self.memory_import(str(data.get('channel', '')), data.get('document'), confirmed=data.get('confirmed') is True)
        if action == 'container_create':
            return self.memory_container_create(str(data.get('channel', '')), data.get('title', ''), data.get('description', ''))
        if action == 'container_update':
            return self.memory_container_update(str(data.get('id', '')), data.get('title', ''), data.get('description', ''), data.get('expected_revision'))
        if action == 'container_delete':
            return self.memory_container_delete(str(data.get('id', '')), data.get('expected_revision'), confirmed=data.get('confirmed') is True)
        if action == 'assign':
            return self.memory_assign(str(data.get('id', '')), data.get('container_id', ''), data.get('expected_revision'))
        if action == 'container_export':
            return self.memory_container_export(str(data.get('id', '')))
        if action == 'container_import':
            return self.memory_container_import(str(data.get('channel', '')), data.get('document'), confirmed=data.get('confirmed') is True)
        raise ValueError('Unknown memory capsule action.')
