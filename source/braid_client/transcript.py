"""Bounded, snapshot-stable inspection of preserved conversation turns.

Pagination is independent of inference eligibility. Reading an old turn does
not supply it to a model or alter Channel permissions.
"""
from __future__ import annotations

import base64
import binascii
import json
import math
import re


MAX_PAGE_SIZE = 100
_CURSOR_CHARACTERS = re.compile(r'[A-Za-z0-9_-]{1,2048}\Z')
_CURSOR_KEYS = {'v', 'thread', 'created', 'id', 'snapshot'}
_SQLITE_MAX_INTEGER = (1 << 63) - 1


def _page_cursor(thread, turn, snapshot):
    record = {'v': 1, 'thread': thread, 'created': turn['created'],
              'id': turn['id'], 'snapshot': snapshot}
    return base64.urlsafe_b64encode(json.dumps(
        record, ensure_ascii=True, separators=(',', ':'), sort_keys=True,
        allow_nan=False).encode('ascii')).decode('ascii').rstrip('=')


def _read_cursor(value, thread):
    error = 'Invalid conversation page cursor. Reload the latest conversation page.'
    if not isinstance(value, str) or not _CURSOR_CHARACTERS.fullmatch(value):
        raise ValueError(error)
    def unique_fields(pairs):
        record = {}
        for key, item in pairs:
            if key in record:
                raise ValueError(error)
            record[key] = item
        return record

    try:
        raw = base64.b64decode(value + '=' * (-len(value) % 4),
                               altchars=b'-_', validate=True)
        record = json.loads(raw, object_pairs_hook=unique_fields)
    except (ValueError, UnicodeError, binascii.Error) as exc:
        raise ValueError(error) from exc
    if (not isinstance(record, dict) or set(record) != _CURSOR_KEYS or
            type(record['v']) is not int or record['v'] != 1 or
            record['thread'] != thread or
            not isinstance(record['id'], str) or not 1 <= len(record['id']) <= 128 or
            type(record['created']) not in (int, float) or
            (type(record['created']) is int and abs(record['created']) > _SQLITE_MAX_INTEGER) or
            not math.isfinite(record['created']) or
            type(record['snapshot']) is not int or not 1 <= record['snapshot'] <= _SQLITE_MAX_INTEGER):
        raise ValueError(error)
    return record


def thread_page(service, ident, *, before=None, limit=50):
    """Return one chronological page, newest page first, using an opaque cursor.

    A cursor binds the thread, oldest returned (created, id) key, and the first
    page's rowid ceiling. This gives a stable traversal even when later turns
    have equal or backdated timestamps. The total is for that same snapshot.
    """
    if type(limit) is not int or not 1 <= limit <= MAX_PAGE_SIZE:
        raise ValueError('Choose a conversation page size from 1 to 100.')
    if not isinstance(ident, str) or not 1 <= len(ident) <= 128:
        raise ValueError('Conversation not found.')
    cursor = _read_cursor(before, ident) if before is not None else None
    with service._db() as db:
        # Keep metadata, count, and rows from one short read transaction.
        if not db.in_transaction:
            db.execute('BEGIN')
        row = db.execute('SELECT * FROM c6_threads WHERE id=?', (ident,)).fetchone()
        if row is None:
            raise ValueError('Conversation not found.')
        snapshot = cursor['snapshot'] if cursor else db.execute(
            'SELECT COALESCE(MAX(rowid),0) FROM c6_turns WHERE thread=?',
            (ident,)).fetchone()[0]
        if cursor:
            anchor = db.execute(
                'SELECT created FROM c6_turns WHERE thread=? AND id=? AND rowid<=?',
                (ident, cursor['id'], snapshot)).fetchone()
            if anchor is None or anchor['created'] != cursor['created']:
                raise ValueError('Conversation page cursor no longer matches a saved turn. Reload the latest page.')
        total = db.execute(
            'SELECT COUNT(*) FROM c6_turns WHERE thread=? AND rowid<=?',
            (ident, snapshot)).fetchone()[0]
        query = 'SELECT * FROM c6_turns WHERE thread=? AND rowid<=?'
        parameters = [ident, snapshot]
        if cursor:
            query += ' AND (created<? OR (created=? AND id<?))'
            parameters.extend((cursor['created'], cursor['created'], cursor['id']))
        query += ' ORDER BY created DESC,id DESC LIMIT ?'
        parameters.append(limit + 1)
        rows = db.execute(query, parameters).fetchall()
    has_more = len(rows) > limit
    rows = rows[:limit]
    return {**dict(row),
            'turns': [dict(turn, payload=json.loads(turn['payload'])) for turn in reversed(rows)],
            'pagination': {'has_more': has_more,
                           'next_before': _page_cursor(ident, rows[-1], snapshot) if has_more else None,
                           'total': total, 'limit': limit}}
