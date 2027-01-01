"""Preserved transcript inspection is complete, bounded, and append-stable."""
import base64
from contextlib import contextmanager
import json
import sqlite3

import pytest

from braid_client.transcript import thread_page


class Store:
    def __init__(self, path):
        self.path = path
        with self._db() as db:
            db.executescript('''
                CREATE TABLE c6_threads(id TEXT PRIMARY KEY, channel TEXT NOT NULL,
                    title TEXT NOT NULL, created REAL NOT NULL);
                CREATE TABLE c6_turns(id TEXT PRIMARY KEY, thread TEXT NOT NULL,
                    question TEXT NOT NULL, state TEXT NOT NULL, created REAL NOT NULL,
                    payload TEXT NOT NULL);
                CREATE INDEX c6_turns_thread ON c6_turns(thread,created);
            ''')
            db.executemany('INSERT INTO c6_threads VALUES (?,?,?,?)',
                           [(name, 'channel', name, 1.0) for name in ('alpha', 'beta', 'empty')])

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def add(self, number, *, thread='alpha', created=None):
        ident = f'{number:032x}'
        with self._db() as db:
            db.execute('INSERT INTO c6_turns VALUES (?,?,?,?,?,?)',
                       (ident, thread, f'Question {number}', 'done',
                        float(number if created is None else created),
                        json.dumps({'result': {'response': f'Answer {number}'}})))
        return ident


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / 'transcripts.sqlite3')


def decode(cursor):
    return json.loads(base64.urlsafe_b64decode(cursor + '=' * (-len(cursor) % 4)))


def encode(record):
    return base64.urlsafe_b64encode(json.dumps(record).encode()).decode().rstrip('=')


def test_more_than_100_turns_are_reachable_once_in_order(store):
    expected = [store.add(i) for i in range(237)]
    pages = []
    cursor = None
    while True:
        page = thread_page(store, 'alpha', before=cursor, limit=37)
        assert page['title'] == 'alpha' and page['channel'] == 'channel'
        assert len(page['turns']) <= 37
        assert page['pagination']['total'] == 237
        assert page['pagination']['limit'] == 37
        assert [turn['created'] for turn in page['turns']] == sorted(turn['created'] for turn in page['turns'])
        assert all(isinstance(turn['payload'], dict) for turn in page['turns'])
        pages.insert(0, [turn['id'] for turn in page['turns']])
        cursor = page['pagination']['next_before']
        if not page['pagination']['has_more']:
            assert cursor is None
            break
        assert cursor
    assert [ident for page in pages for ident in page] == expected


def test_equal_timestamps_use_id_as_stable_tiebreaker(store):
    expected = [store.add(i, created=12.25) for i in reversed(range(111))]
    pages = []
    cursor = None
    while True:
        page = thread_page(store, 'alpha', before=cursor, limit=13)
        pages.insert(0, [turn['id'] for turn in page['turns']])
        cursor = page['pagination']['next_before']
        if cursor is None:
            break
    assert [ident for page in pages for ident in page] == sorted(expected)


def test_new_appends_do_not_shift_pages_or_snapshot_total(store):
    expected = [store.add(i, created=20) for i in range(8)]
    latest = thread_page(store, 'alpha', limit=3)
    store.add(101, created=1000)
    store.add(102, created=20)
    store.add(103, created=-1000)
    older = thread_page(store, 'alpha', before=latest['pagination']['next_before'], limit=3)
    oldest = thread_page(store, 'alpha', before=older['pagination']['next_before'], limit=3)
    assert [turn['id'] for page in (oldest, older, latest) for turn in page['turns']] == expected
    assert all(page['pagination']['total'] == 8 for page in (latest, older, oldest))
    assert not oldest['pagination']['has_more']
    assert thread_page(store, 'alpha')['pagination']['total'] == 11


@pytest.mark.parametrize('limit', [True, False, 0, -1, 101, 1.0, '50', None])
def test_invalid_limits_are_rejected(store, limit):
    with pytest.raises(ValueError, match='page size'):
        thread_page(store, 'alpha', limit=limit)


@pytest.mark.parametrize('cursor', ['', '!', 'A', 'a' * 2049, 3, True, [], {}, 'e30'])
def test_malformed_cursors_are_rejected(store, cursor):
    with pytest.raises(ValueError, match='cursor'):
        thread_page(store, 'alpha', before=cursor)


def test_cursor_cannot_cross_thread_or_forge_anchor(store):
    for i in range(3):
        store.add(i)
    cursor = thread_page(store, 'alpha', limit=1)['pagination']['next_before']
    with pytest.raises(ValueError, match='cursor'):
        thread_page(store, 'beta', before=cursor)
    record = decode(cursor)
    record['created'] += 0.5
    with pytest.raises(ValueError, match='cursor'):
        thread_page(store, 'alpha', before=encode(record))
    record['created'] -= 0.5
    record['id'] = 'missing'
    with pytest.raises(ValueError, match='cursor'):
        thread_page(store, 'alpha', before=encode(record))


@pytest.mark.parametrize('changes', [
    {'v': True}, {'v': 2}, {'snapshot': True}, {'snapshot': 0},
    {'snapshot': 1.5}, {'created': True}, {'created': float('nan')},
    {'created': float('inf')}, {'created': 10 ** 400},
    {'snapshot': 1 << 63}, {'id': []}, {'id': ''}, {'extra': 1},
])
def test_cursor_record_types_and_fields_are_validated(store, changes):
    for i in range(3):
        store.add(i)
    cursor = thread_page(store, 'alpha', limit=1)['pagination']['next_before']
    with pytest.raises(ValueError, match='cursor'):
        thread_page(store, 'alpha', before=encode(decode(cursor) | changes))


def test_duplicate_cursor_fields_are_rejected(store):
    raw = b'{"v":1,"v":1,"thread":"alpha","created":1.0,"id":"one","snapshot":1}'
    cursor = base64.urlsafe_b64encode(raw).decode().rstrip('=')
    with pytest.raises(ValueError, match='cursor'):
        thread_page(store, 'alpha', before=cursor)


def test_empty_and_missing_conversations(store):
    page = thread_page(store, 'empty')
    assert page['turns'] == []
    assert page['pagination'] == {'has_more': False, 'next_before': None, 'total': 0, 'limit': 50}
    with pytest.raises(ValueError, match='not found'):
        thread_page(store, 'missing')
