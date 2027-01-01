"""Exact recovery, additive migration, transactional history, and authority bounds."""
import copy
import hashlib
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest

from braid_client import memory_capsules as memory
from braid_client import memory_history as mh
from braid_client.channel_protocol import canonical
from braid_client.messenger import MessengerService
from tests.test_inference195 import service
from tests.test_memory_capsules21 import fields, make, include, enable
from tests.test_memory_containers22 import group, grouped, bundle


def restore(s, capsule, source=1, **kw):
    ident = capsule['id'] if isinstance(capsule, dict) else capsule
    current = s.memory_history(ident)['current_revision']
    return s.memory_restore(ident, source, current, confirmed=True, **kw)


def state(s):
    with s._db() as db:
        return {table: [tuple(row) for row in db.execute('SELECT * FROM ' + table)] for table in
                ('m21_capsules', 'm21_selection', 'm22_containers', 'm22_capsule_containers',
                 'm23_capsule_revisions', 'm23_capsule_heads')}


def test_create_edit_delete_restore_are_new_exact_excluded_versions(service):
    s = service; c = s.create_channel('Recoverable mission'); a = make(s, c, mission='Original 日本語 🧶')
    include(s, c, [a['id']]); enable(s, c)
    assert s.memory_history(a['id'])['revisions'][0]['operation'] == 'create'
    s.memory_update(a['id'], fields(mission='Corrected source'), 1)
    s.memory_delete(a['id'], 2, confirmed=True)
    assert s.memory_list(c['id'])['capsules'] == [] and s.memory_context(c['id'], True) == []
    deleted = s.memory_trash(c['id'])['capsules'][0]
    assert deleted['revision'] == 3 and deleted['mission'] == 'Corrected source'
    assert s.memory_history(a['id'])['deleted']
    result = restore(s, a)
    current = s.memory_get(a['id'])
    assert result['restored_revision'] == 4 and current['revision'] == 4
    assert current['mission'] == a['mission'] and not current['included']
    assert current['created'] == a['created'] and current['provenance'] == a['provenance']
    assert s.memory_trash(c['id'])['capsules'] == [] and s.memory_context(c['id'], True) == []
    history = s.memory_history(a['id'])
    assert [r['revision'] for r in history['revisions']] == [4, 3, 2, 1]
    assert [r['operation'] for r in history['revisions']] == ['restore', 'delete', 'edit', 'create']
    assert history['revisions'][0]['source_revision'] == 1
    assert all(r['source_revision'] is None for r in history['revisions'][1:])
    assert history['revisions'][1]['capsule']['deleted'] is True
    assert history['revisions'][-1]['capsule']['mission'] == a['mission']
    assert all('included' not in r['capsule'] for r in history['revisions'])
    assert all(r['sha256'] == hashlib.sha256(canonical(r['capsule'])).hexdigest() for r in history['revisions'])


def test_restore_current_and_deleted_snapshot_never_rewinds_revision(service):
    s = service; c = s.create_channel('Version order'); a = make(s, c)
    restore(s, a)
    assert s.memory_get(a['id'])['revision'] == 2
    s.memory_delete(a['id'], 2, confirmed=True)
    restore(s, a, source=3)
    assert s.memory_get(a['id'])['revision'] == 4
    s.memory_update(a['id'], fields(mission='Further correction'), 4)
    restore(s, a, source=2)
    assert s.memory_get(a['id'])['revision'] == 6


def test_selection_is_not_a_version_or_restorable_permission(service):
    s = service; c = s.create_channel('Permission isolation'); a = make(s, c)
    before = s.memory_history(a['id'])
    include(s, c, [a['id']]); enable(s, c); include(s, c, [])
    assert s.memory_history(a['id']) == before
    restore(s, a)
    assert not s.memory_get(a['id'])['included']
    assert s.channel(c['id'])['policy']['send_to'] == [] and s.approval_contexts() == []


def test_moves_and_container_removal_preserve_original_relationships(service):
    s = service; c = s.create_channel('Organization'); old = group(s, c, title='Old'); new = group(s, c, title='New')
    a = grouped(s, c, old)
    s.memory_assign(a['id'], new['id'], 1)
    s.memory_container_delete(new['id'], s.memory_container_get(new['id'])['revision'], confirmed=True)
    history = s.memory_history(a['id'])['revisions']
    assert [r['operation'] for r in history] == ['container_removed', 'move', 'create']
    assert [r['capsule']['container_id'] for r in history] == ['', new['id'], old['id']]
    result = restore(s, a, source=2)
    assert result['container_fallback'] and 'Unfiled' in result['warning']
    assert s.memory_get(a['id'])['container_id'] == ''
    restore(s, a, source=1)
    assert s.memory_get(a['id'])['container_id'] == old['id']


def test_restored_container_can_be_chosen_explicitly_in_same_channel(service):
    s = service; c = s.create_channel('Destination'); a = make(s, c); g = group(s, c)
    restore(s, a, container_id=g['id'])
    assert s.memory_get(a['id'])['container_id'] == g['id']
    restore(s, a, container_id='')
    assert s.memory_get(a['id'])['container_id'] == ''


@pytest.mark.parametrize('bad', ['foreign', 'missing', True, 9, []])
def test_invalid_explicit_restore_destination_rolls_back(service, bad):
    s = service; c = s.create_channel('Source'); a = make(s, c); other = s.create_channel('Other'); foreign = group(s, other)
    destination = foreign['id'] if bad == 'foreign' else ('f' * 32 if bad == 'missing' else bad)
    before = state(s)
    with pytest.raises(ValueError): restore(s, a, container_id=destination)
    assert state(s) == before


def test_restore_capacity_checks_are_atomic(service, monkeypatch):
    s = service; c = s.create_channel('Limits'); a = make(s, c); s.memory_delete(a['id'], 1, confirmed=True)
    b = make(s, c); before = state(s)
    monkeypatch.setattr(memory, 'MAX_CAPSULES', 1)
    with pytest.raises(ValueError, match='limit'): restore(s, a)
    assert state(s) == before
    monkeypatch.setattr(memory, 'MAX_CAPSULES', 1000)
    g = group(s, c); s.memory_assign(b['id'], g['id'], 1); before = state(s)
    monkeypatch.setattr(memory, 'MAX_CONTAINER_CAPSULES', 1)
    with pytest.raises(ValueError, match='container'): restore(s, a, container_id=g['id'])
    assert state(s) == before


@pytest.mark.parametrize('revision,expected,confirmed', [(True, 1, True), (1, True, True), (0, 1, True), (2, 1, True), (1, 9, True), (1, 1, False), (1, 1, 'true')])
def test_restore_requires_exact_source_current_revision_and_confirmation(service, revision, expected, confirmed):
    s = service; c = s.create_channel('Review'); a = make(s, c); before = state(s)
    with pytest.raises(ValueError):
        s.memory_restore(a['id'], revision, expected, confirmed=confirmed)
    assert state(s) == before


def test_archived_channel_history_remains_readable_but_restore_is_blocked(service):
    s = service; c = s.create_channel('Archived'); a = make(s, c); s.memory_delete(a['id'], 1, confirmed=True)
    s.update_channel(c['id'], {'archived': True}, s.channel(c['id'])['revision'])
    assert s.memory_history(a['id'])['deleted'] and s.memory_revision(a['id'], 1)['capsule']['mission']
    assert s.memory_trash(c['id'])['capsules']
    with pytest.raises(ValueError, match='Restore this Channel'): restore(s, a)


def test_history_rows_cannot_be_updated_or_deleted_through_sql(service):
    s = service; c = s.create_channel('Immutable'); a = make(s, c); before = state(s)
    for sql in ('UPDATE m23_capsule_revisions SET operation="forged"', 'DELETE FROM m23_capsule_revisions'):
        with pytest.raises(sqlite3.IntegrityError, match='immutable'):
            with s._db() as db: db.execute(sql)
    assert state(s) == before


@pytest.mark.parametrize('operation', ['edit', 'move', 'delete', 'restore', 'container_remove'])
def test_history_write_failure_rolls_back_every_part_of_mutation(service, operation):
    s = service; c = s.create_channel('Atomic recovery'); g = group(s, c); a = grouped(s, c, g)
    include(s, c, [a['id']]); before = state(s)
    with s._db() as db:
        db.execute('''CREATE TRIGGER reject_history_append BEFORE INSERT ON m23_capsule_revisions
                      WHEN NEW.revision>1 BEGIN SELECT RAISE(ABORT,'fixture history failure'); END''')
    with pytest.raises(sqlite3.IntegrityError, match='fixture history failure'):
        if operation == 'edit': s.memory_update(a['id'], fields(mission='Must roll back'), 1)
        elif operation == 'move': s.memory_assign(a['id'], '', 1)
        elif operation == 'delete': s.memory_delete(a['id'], 1, confirmed=True)
        elif operation == 'restore': restore(s, a)
        else: s.memory_container_delete(g['id'], s.memory_container_get(g['id'])['revision'], confirmed=True)
    assert state(s) == before


def test_failed_container_import_leaves_no_history_or_new_active_records(service):
    s = service; c = s.create_channel('Origin'); doc = bundle(s, c); other = s.create_channel('Destination'); before = state(s)
    with s._db() as db:
        db.execute('''CREATE TRIGGER reject_new_history BEFORE INSERT ON m23_capsule_revisions
                      BEGIN SELECT RAISE(ABORT,'fixture history failure'); END''')
    with pytest.raises(sqlite3.IntegrityError): s.memory_container_import(other['id'], doc, confirmed=True)
    assert state(s) == before


def test_imported_history_preserves_provenance_but_portability_stays_compatible(service):
    s = service; c = s.create_channel('Origin'); a = make(s, c); doc = s.memory_action('export', {'id': a['id']})
    destination = s.create_channel('Destination'); view = s.memory_import(destination['id'], doc, confirmed=True)
    imported = s.memory_get(view['capsule_id'])
    entry = s.memory_history(imported['id'])['revisions'][0]
    assert entry['operation'] == 'import' and entry['capsule']['provenance'] == imported['provenance']
    s.memory_update(imported['id'], fields(mission='Edited imported text'), 1)
    restore(s, imported)
    restored = s.memory_get(imported['id'])
    assert restored['provenance'] == imported['provenance'] and not restored['included']
    exported = s.memory_action('export', {'id': imported['id']})
    assert exported['schema'] == doc['schema'] and set(exported) == set(doc)
    assert 'provenance' not in exported['capsule']


def test_history_pagination_returns_all_exact_revisions_once(service):
    s = service; c = s.create_channel('Long history'); a = make(s, c)
    for number in range(1, 25): s.memory_update(a['id'], fields(mission=f'Version {number + 1}'), number)
    numbers, before = [], None
    while True:
        page = s.memory_history(a['id'], before=before, limit=7)
        numbers.extend(r['revision'] for r in page['revisions'])
        assert page['pagination']['total'] == 25
        if not page['pagination']['has_more']: break
        before = page['pagination']['next_before']
    assert numbers == list(range(25, 0, -1))


def test_trash_pagination_and_channel_isolation(service):
    s = service; c = s.create_channel('Trash'); ids = []
    for i in range(5):
        a = make(s, c, title=f'Deleted {i}'); ids.append(a['id']); s.memory_delete(a['id'], 1, confirmed=True)
    first = s.memory_trash(c['id'], limit=2); second = s.memory_trash(c['id'], before=first['pagination']['next_before'], limit=2)
    third = s.memory_trash(c['id'], before=second['pagination']['next_before'], limit=2)
    assert set(x['id'] for page in (first, second, third) for x in page['capsules']) == set(ids)
    other = s.create_channel('Other')
    with pytest.raises(ValueError, match='cursor'): s.memory_trash(other['id'], before=first['pagination']['next_before'])
    restore(s, first['capsules'][-1])
    with pytest.raises(ValueError, match='cursor'): s.memory_trash(c['id'], before=first['pagination']['next_before'])


@pytest.mark.parametrize('bad', [True, 0, 101, 1.5, '50', None])
def test_history_and_trash_limits_are_bounded_and_typed(service, bad):
    s = service; c = s.create_channel('Bounded'); a = make(s, c)
    with pytest.raises(ValueError): s.memory_history(a['id'], limit=bad)
    with pytest.raises(ValueError): s.memory_trash(c['id'], limit=bad)


def drop_history(s):
    with s._db() as db:
        db.execute('DROP TABLE m23_capsule_heads'); db.execute('DROP TABLE m23_capsule_revisions')


def test_legacy_migration_preserves_current_text_selection_and_unknown_history_gap(service):
    s = service; c = s.create_channel('Migration'); a = make(s, c); s.memory_update(a['id'], fields(mission='Current surviving revision'), 1)
    include(s, c, [a['id']]); enable(s, c); before = s.memory_context(c['id'], True)
    with s._db() as db: original = [tuple(r) for r in db.execute('SELECT * FROM m21_capsules')]
    drop_history(s); mh.init_history(s)
    history = s.memory_history(a['id'])
    assert history['history_start_revision'] == 2 and history['pagination']['total'] == 1
    assert history['revisions'][0]['operation'] == 'migrated_baseline'
    assert s.memory_context(c['id'], True) == before
    with s._db() as db: assert [tuple(r) for r in db.execute('SELECT * FROM m21_capsules')] == original
    saved = state(s); mh.init_history(s); assert state(s) == saved
    with pytest.raises(ValueError, match='before upgrade'): s.memory_revision(a['id'], 1)


def test_failed_migration_rolls_back_new_tables_and_keeps_all_legacy_rows(service):
    s = service; c = s.create_channel('Failed upgrade'); make(s, c); b = make(s, c)
    drop_history(s)
    with s._db() as db:
        db.execute('UPDATE m21_capsules SET fields=? WHERE id=?', (canonical(fields(mission='')).decode(), b['id']))
        saved = [tuple(r) for r in db.execute('SELECT * FROM m21_capsules')]
    with pytest.raises(ValueError): mh.init_history(s)
    with s._db() as db:
        assert [tuple(r) for r in db.execute('SELECT * FROM m21_capsules')] == saved
        assert db.execute("SELECT name FROM sqlite_master WHERE name LIKE 'm23_%'").fetchall() == []


def test_history_and_trash_survive_restart_with_exact_prior_versions(service):
    s = service; c = s.create_channel('Restart'); a = make(s, c); s.memory_update(a['id'], fields(mission='Latest'), 1)
    s.memory_delete(a['id'], 2, confirmed=True); expected = s.memory_history(a['id'])
    key, inbox, home = s.key, s.inbox, s.home; s.close()
    resumed = MessengerService(key, inbox, home)
    try:
        assert resumed.memory_history(a['id']) == expected
        restore(resumed, a)
        assert resumed.memory_get(a['id'])['revision'] == 4
    finally: resumed.close()
    again = MessengerService(key, inbox, home)
    try:
        assert again.memory_history(a['id'])['current_revision'] == 4
        assert again.memory_get(a['id'])['mission'] == a['mission'] and not again.memory_get(a['id'])['included']
    finally: again.close()


def test_corrupt_saved_source_cannot_be_restored_or_supplied(service):
    s = service; c = s.create_channel('Integrity'); a = make(s, c); include(s, c, [a['id']]); enable(s, c)
    with s._db() as db:
        db.execute('DROP TRIGGER m23_history_no_update')
        db.execute("UPDATE m23_capsule_revisions SET sha256='damaged' WHERE capsule_id=?", (a['id'],))
    for action in (lambda: s.memory_history(a['id']), lambda: s.memory_context(c['id'], True), lambda: restore(s, a)):
        with pytest.raises(ValueError, match='integrity'): action()


def test_concurrent_restores_require_current_head_and_append_once(service):
    s = service; c = s.create_channel('Concurrent'); a = make(s, c)
    def attempt():
        try: return s.memory_restore(a['id'], 1, 1, confirmed=True)
        except ValueError as exc: return str(exc)
    with ThreadPoolExecutor(max_workers=2) as pool: results = list(pool.map(lambda _: attempt(), range(2)))
    assert sum(isinstance(result, dict) for result in results) == 1
    assert s.memory_history(a['id'])['current_revision'] == 2
