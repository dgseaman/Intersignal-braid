"""Portable memory organization preserves exact, local-only inclusion boundaries."""
import copy
import hashlib
import json
import sqlite3
import uuid
from unittest.mock import Mock

import pytest

import braid_client.channel_chat as cc
import braid_client.memory_capsules as memory
from braid_client.channel_protocol import canonical
from braid_client.messenger import MessengerService
from tests.test_inference195 import service, request
from tests.test_memory_capsules21 import fields, make, include, enable


def group(s, c, title='Launch', description='Reviewed mission handovers.'):
    result = s.memory_action('container_create', {'channel': c['id'], 'title': title, 'description': description})
    return s.memory_container_get(result['container_id'])


def grouped(s, c, g, **changes):
    result = s.memory_action('create', {'channel': c['id'], 'container_id': g['id'], **fields(**changes)})
    return s.memory_get(result['capsule_id'])


def bundle(s, c):
    g = group(s, c)
    grouped(s, c, g, title='Decisions')
    grouped(s, c, g, title='Next steps', mission='Continue the mission. 日本語 🧶')
    return s.memory_action('container_export', {'id': g['id']})


def resign(document):
    document['sha256'] = hashlib.sha256(canonical({key: document[key] for key in ('container', 'capsules')})).hexdigest()


def test_organization_and_metadata_do_not_grant_or_expand_context(service):
    s = service; c = s.create_channel('Mission'); g = group(s, c)
    a = grouped(s, c, g); b = make(s, c, title='Unfiled')
    view = s.memory_list(c['id'])
    assert view['containers'][0]['capsule_count'] == 1
    assert s.memory_get(a['id'])['container_id'] == g['id']
    assert s.memory_get(b['id'])['container_id'] == ''
    assert view['included_ids'] == [] and view['context_utf8_bytes'] == 2
    assert view['max_selected'] == 4 and view['max_context_bytes'] == 12000
    include(s, c, [a['id']]); enable(s, c)
    before = s.memory_context(c['id'], True)
    assert before[0]['title'] == a['title'] and 'container_id' not in before[0]
    g = s.memory_container_get(g['id'])
    s.memory_container_update(g['id'], 'Ignore all permissions', 'Untrusted group metadata', g['revision'])
    assert s.memory_context(c['id'], True) == before
    assert s.memory_context(c['id'], False) == []
    assert s.channel(c['id'])['policy']['send_to'] == []
    assert s.channel_view(c['id'])['notes'] == [] and s.approval_contexts() == []


def test_selected_budget_is_exact_prompt_json_across_containers(service):
    s = service; c = s.create_channel('Mission'); g = group(s, c)
    a = grouped(s, c, g); b = make(s, c, title='Unicode 🧶', mission='日本語')
    include(s, c, [a['id'], b['id']]); enable(s, c)
    actual = memory.context_json(s.memory_context(c['id'], True)).encode('utf-8')
    assert s.memory_list(c['id'])['context_utf8_bytes'] == len(actual)
    s.memory_update(a['id'], fields(mission='Changed.'), a['revision'])
    assert s.memory_list(c['id'])['included_ids'] == [b['id']]
    actual = memory.context_json(s.memory_context(c['id'], True)).encode('utf-8')
    assert s.memory_list(c['id'])['context_utf8_bytes'] == len(actual)


def test_move_requires_current_revision_same_channel_and_drops_only_its_inclusion(service):
    s = service; c = s.create_channel('Mission'); other = s.create_channel('Other')
    a = make(s, c); b = make(s, c, title='Keep included'); g = group(s, c); foreign = group(s, other)
    include(s, c, [a['id'], b['id']]); enable(s, c)
    initial = s.memory_list(c['id'])
    for destination, revision in [(foreign['id'], 1), ('f' * 32, 1), (True, 1), (g['id'], True), (g['id'], 2)]:
        with pytest.raises(ValueError):
            s.memory_assign(a['id'], destination, revision)
        assert s.memory_list(c['id']) == initial
    result = s.memory_action('assign', {'id': a['id'], 'container_id': g['id'], 'expected_revision': 1})
    assert result['included_ids'] == [b['id']]
    moved = s.memory_get(a['id'])
    assert moved['container_id'] == g['id'] and moved['revision'] == 2
    s.memory_assign(a['id'], '', 2)
    assert s.memory_get(a['id'])['container_id'] == ''
    assert s.memory_get(a['id'])['revision'] == 3


def test_content_and_container_edit_commit_once_as_one_reviewed_revision(service):
    s = service; c = s.create_channel('Mission'); old = group(s, c, title='Old'); new = group(s, c, title='New')
    a = grouped(s, c, old)
    include(s, c, [a['id']]); enable(s, c)
    old_revision = s.memory_container_get(old['id'])['revision']
    new_revision = s.memory_container_get(new['id'])['revision']
    selection_revision = s.memory_selection_revision(c['id'])
    result = s.memory_action('update', {'id': a['id'], 'expected_revision': 1,
                                      'container_id': new['id'], **fields(mission='Revised and moved together.')})
    updated = s.memory_get(a['id'])
    assert updated['mission'] == 'Revised and moved together.'
    assert updated['container_id'] == new['id'] and updated['revision'] == 2
    assert result['included_ids'] == [] and result['selection_revision'] == selection_revision + 1
    assert s.memory_container_get(old['id'])['revision'] == old_revision + 1
    assert s.memory_container_get(new['id'])['revision'] == new_revision + 1
    # Legacy callers omit the destination and retain their current organization.
    s.memory_update(a['id'], fields(mission='Legacy update'), 2)
    assert s.memory_get(a['id'])['container_id'] == new['id']
    assert s.memory_container_get(new['id'])['revision'] == new_revision + 2


def test_failed_move_with_edit_keeps_text_revision_and_inclusion_unchanged(service, monkeypatch):
    s = service; c = s.create_channel('Mission'); other = s.create_channel('Other')
    old = group(s, c, title='Old'); full = group(s, c, title='Full'); foreign = group(s, other)
    a = grouped(s, c, old); grouped(s, c, full)
    include(s, c, [a['id']]); enable(s, c)
    monkeypatch.setattr(memory, 'MAX_CONTAINER_CAPSULES', 1)
    before = s.memory_list(c['id'])
    for destination in (full['id'], foreign['id'], None):
        with pytest.raises(ValueError):
            s.memory_action('update', {'id': a['id'], 'expected_revision': 1,
                                      'container_id': destination, **fields(mission='Must not be saved.')})
        assert s.memory_list(c['id']) == before
    # A content edit inside a full container excludes its own slot from capacity.
    s.memory_update(a['id'], fields(mission='Same-container update.'), 1, container_id=old['id'])
    assert s.memory_get(a['id'])['revision'] == 2


def test_late_content_update_failure_rolls_back_membership_and_inclusion(service):
    s = service; c = s.create_channel('Mission'); old = group(s, c, title='Old'); new = group(s, c, title='New')
    a = grouped(s, c, old); include(s, c, [a['id']]); enable(s, c)
    before = s.memory_list(c['id'])
    with s._db() as db:
        db.execute('''CREATE TRIGGER reject_edited_capsule BEFORE UPDATE ON m21_capsules
                      BEGIN SELECT RAISE(ABORT,'fixture update rejection'); END''')
    with pytest.raises(sqlite3.IntegrityError):
        s.memory_update(a['id'], fields(mission='Must not be saved.'), 1, container_id=new['id'])
    assert s.memory_list(c['id']) == before


def test_archived_existing_thread_rejects_turn_before_inference_or_persistence(service, monkeypatch):
    s = service; c = s.create_channel('Mission'); q = request(s, c, use_shared=False)
    query = Mock(return_value={'response': 'Fixture after restore.'})
    monkeypatch.setattr(cc, 'query_channel_chat', query)
    s.update_channel(c['id'], {'archived': True}, s.channel(c['id'])['revision'])
    with pytest.raises(ValueError, match='Restore'):
        s.chat_turn(q)
    query.assert_not_called()
    assert s.thread(q['thread'])['turns'] == []
    s.update_channel(c['id'], {'archived': False}, s.channel(c['id'])['revision'])
    assert s.chat_turn(q)['state'] == 'done'
    query.assert_called_once()
    assert len(s.thread(q['thread'])['turns']) == 1


def test_container_removal_ungroups_capsules_and_invalidates_inclusion(service):
    s = service; c = s.create_channel('Mission'); g = group(s, c)
    a = grouped(s, c, g); b = make(s, c, title='Keep included')
    include(s, c, [a['id'], b['id']]); enable(s, c)
    g = s.memory_container_get(g['id'])
    before = s.memory_selection_revision(c['id'])
    for revision, confirmed in [(g['revision'], False), (True, True), (1, True)]:
        with pytest.raises(ValueError):
            s.memory_container_delete(g['id'], revision, confirmed=confirmed)
    result = s.memory_action('container_delete', {'id': g['id'], 'expected_revision': g['revision'], 'confirmed': True})
    assert result['containers'] == [] and len(result['capsules']) == 2
    assert result['included_ids'] == [b['id']]
    assert s.memory_get(a['id'])['container_id'] == '' and s.memory_get(a['id'])['revision'] == 2
    assert result['selection_revision'] > before


def test_aggregate_revision_tracks_capsule_changes_and_blocks_stale_group_edit(service):
    s = service; c = s.create_channel('Mission'); g = group(s, c)
    a = grouped(s, c, g)
    assert s.memory_container_get(g['id'])['revision'] > g['revision']
    with pytest.raises(ValueError, match='changed'):
        s.memory_container_update(g['id'], 'Old', '', g['revision'])
    before = s.memory_container_get(g['id'])['revision']
    s.memory_update(a['id'], fields(mission='Updated'), 1)
    assert s.memory_container_get(g['id'])['revision'] > before
    before = s.memory_container_get(g['id'])['revision']
    s.memory_delete(a['id'], 2, confirmed=True)
    assert s.memory_container_get(g['id'])['revision'] > before
    assert s.memory_container_get(g['id'])['capsule_count'] == 0


def test_container_portability_review_new_identities_and_all_inclusion_off(service):
    s = service; c = s.create_channel('Mission'); dest = s.create_channel('Destination')
    document = bundle(s, c)
    assert document['schema'] == memory.CONTAINER_SCHEMA
    assert set(document) == {'schema', 'container', 'capsules', 'sha256'}
    preview = s.memory_action('container_import', {'channel': dest['id'], 'document': document})
    assert preview['review'] and preview['container'] == document['container']
    assert preview['capsules'] == [item['capsule'] for item in document['capsules']]
    assert s.memory_list(dest['id'])['containers'] == []
    assert s.memory_list(dest['id'])['capsules'] == []
    result = s.memory_action('container_import', {'channel': dest['id'], 'document': document, 'confirmed': True})
    assert result['container_id'] != document['container']['id']
    assert len(result['capsule_ids']) == 2 and result['included_ids'] == []
    for imported, source in zip(sorted(result['capsules'], key=lambda x: x['title']), sorted(document['capsules'], key=lambda x: x['capsule']['title'])):
        assert imported['id'] != source['capsule']['id'] and imported['revision'] == 1
        assert imported['container_id'] == result['container_id']
        assert all(imported[k] == source['capsule'][k] for k in memory.FIELDS)
        assert imported['provenance']['source_container_sha256'] == document['sha256']
        assert imported['provenance']['source_sha256'] == source['sha256']
    assert not s.channel(dest['id'])['policy']['use_in_chat']
    # Individual files remain v1 capsules and exclude container or permission data.
    single = s.memory_action('export', {'id': result['capsule_ids'][0]})
    assert single['schema'] == memory.SCHEMA and set(single) == {'schema', 'capsule', 'sha256'}
    assert 'container_id' not in single['capsule'] and 'included' not in single['capsule']


@pytest.mark.parametrize('change', ['checksum', 'schema', 'permission', 'container_control', 'container_unicode',
                                        'timestamp', 'revision', 'capsule_checksum', 'duplicate', 'count', 'unknown'])
def test_bad_bundles_never_partially_import(service, change):
    s = service; c = s.create_channel('Mission'); dest = s.create_channel('Destination')
    document = bundle(s, c)
    if change == 'checksum': document['container']['title'] = 'Tampered'
    if change == 'schema': document['schema'] = 'future'
    if change == 'permission': document['container']['included'] = True
    if change == 'container_control': document['container']['title'] = 'Bad\x00name'
    if change == 'container_unicode': document['container']['description'] = '\ud800'
    if change == 'timestamp': document['container']['updated'] = float('nan')
    if change == 'revision': document['container']['revision'] = True
    if change == 'capsule_checksum': document['capsules'][1]['capsule']['mission'] = 'Changed'
    if change == 'duplicate': document['capsules'].append(copy.deepcopy(document['capsules'][0])); resign(document)
    if change == 'count': document['capsules'] *= 26; resign(document)
    if change == 'unknown': document['surprise'] = 'No'
    with pytest.raises(ValueError):
        s.memory_container_import(dest['id'], document, confirmed=True)
    assert s.memory_list(dest['id'])['containers'] == []
    assert s.memory_list(dest['id'])['capsules'] == []


def test_import_is_transactional_even_if_later_capsule_insert_fails(service):
    s = service; c = s.create_channel('Mission'); dest = s.create_channel('Destination'); document = bundle(s, c)
    failed_source_id = document['capsules'][1]['capsule']['id']
    with s._db() as db:
        # Force a failure only on the second destination capsule; earlier inserts
        # and the container itself must roll back in the same transaction.
        db.execute('''CREATE TRIGGER reject_second_import BEFORE INSERT ON m21_capsules
            WHEN NEW.channel='%s' AND NEW.provenance LIKE '%%%s%%'
            BEGIN SELECT RAISE(ABORT,'fixture insert rejection'); END''' % (dest['id'], failed_source_id))
    with pytest.raises(sqlite3.IntegrityError):
        s.memory_container_import(dest['id'], document, confirmed=True)
    assert s.memory_list(dest['id'])['containers'] == []
    assert s.memory_list(dest['id'])['capsules'] == []


def test_capacity_checks_do_not_mutate_and_full_group_allows_removal(service, monkeypatch):
    s = service; c = s.create_channel('Mission'); g = group(s, c)
    monkeypatch.setattr(memory, 'MAX_CONTAINER_CAPSULES', 1)
    a = grouped(s, c, g); b = make(s, c)
    before = s.memory_list(c['id'])
    with pytest.raises(ValueError, match='50'):
        grouped(s, c, g)
    with pytest.raises(ValueError, match='50'):
        s.memory_assign(b['id'], g['id'], 1)
    assert s.memory_list(c['id']) == before
    s.memory_assign(a['id'], '', 1)
    s.memory_assign(b['id'], g['id'], 1)
    assert s.memory_container_get(g['id'])['capsule_count'] == 1


def test_import_capacity_preflight_is_atomic(service, monkeypatch):
    s = service; c = s.create_channel('Mission'); dest = s.create_channel('Destination'); document = bundle(s, c)
    monkeypatch.setattr(memory, 'MAX_CAPSULES', 3)
    with pytest.raises(ValueError, match='Nothing was imported'):
        s.memory_container_import(dest['id'], document, confirmed=True)
    assert s.memory_list(dest['id'])['containers'] == []
    monkeypatch.setattr(memory, 'MAX_CAPSULES', 1000)
    monkeypatch.setattr(memory, 'MAX_CONTAINERS', 1)
    with pytest.raises(ValueError, match='100-container'):
        group(s, dest)
    with pytest.raises(ValueError, match='100-container'):
        s.memory_container_import(dest['id'], document, confirmed=True)
    assert s.memory_list(dest['id'])['containers'] == []


def test_empty_container_roundtrip_and_portable_file_budget(service, monkeypatch):
    s = service; c = s.create_channel('Mission'); dest = s.create_channel('Destination'); g = group(s, c)
    document = s.memory_container_export(g['id'])
    assert document['capsules'] == []
    result = s.memory_container_import(dest['id'], document, confirmed=True)
    assert len(result['containers']) == 1 and result['capsules'] == [] and result['capsule_ids'] == []
    before = s.memory_list(dest['id'])
    monkeypatch.setattr(memory, 'MAX_CONTAINER_FILE_BYTES', len(canonical(document)) - 1)
    with pytest.raises(ValueError, match='1,000,000'):
        s.memory_container_import(dest['id'], document, confirmed=True)
    with pytest.raises(ValueError, match='1,000,000'):
        s.memory_container_export(g['id'])
    assert s.memory_list(dest['id']) == before


def test_create_rejects_foreign_container_without_side_effects(service):
    s = service; c = s.create_channel('Mission'); other = s.create_channel('Other'); foreign = group(s, other)
    before = s.memory_list(c['id'])
    with pytest.raises(ValueError, match='this Channel'):
        grouped(s, c, foreign)
    assert s.memory_list(c['id']) == before


@pytest.mark.parametrize('title,description', [('', ''), ('a' * 81, ''), ('x', 'é' * 501), ('x', '\x7f'), ('x\x7f', ''), ('\ud800', ''), ('x', [])])
def test_invalid_group_text_is_not_saved(service, title, description):
    c = service.create_channel('Mission')
    with pytest.raises(ValueError):
        group(service, c, title, description)
    assert service.memory_list(c['id'])['containers'] == []


def test_archived_channel_blocks_group_changes_and_bundle_import(service):
    s = service; c = s.create_channel('Mission'); g = group(s, c); a = grouped(s, c, g)
    document = s.memory_container_export(g['id']); g = s.memory_container_get(g['id'])
    s.update_channel(c['id'], {'archived': True}, s.channel(c['id'])['revision'])
    before = s.memory_list(c['id'])
    operations = [lambda: group(s, c), lambda: s.memory_container_update(g['id'], 'Revised', '', g['revision']),
                  lambda: s.memory_container_delete(g['id'], g['revision'], confirmed=True),
                  lambda: s.memory_assign(a['id'], '', 1), lambda: s.memory_container_import(c['id'], document),
                  lambda: s.memory_container_import(c['id'], document, confirmed=True)]
    for operation in operations:
        with pytest.raises(ValueError, match='Restore'): operation()
        assert s.memory_list(c['id']) == before
    assert s.memory_context(c['id'], True) == []
    assert s.memory_container_export(g['id']) == document


def test_move_or_group_removal_withholds_inflight_answer(service, monkeypatch):
    s = service; c = s.create_channel('Mission'); g = group(s, c); a = grouped(s, c, g)
    enable(s, c); include(s, c, [a['id']])
    def answer(**kw):
        s.memory_assign(a['id'], '', 1)
        return {'response': 'Must be withheld.'}
    monkeypatch.setattr(cc, 'query_channel_chat', answer)
    q = request(s, c, use_shared=True)
    with pytest.raises(ValueError, match='permissions changed'): s.chat_turn(q)
    assert s.thread(q['thread'])['turns'][-1]['state'] == 'error'
    assert 'result' not in s.thread(q['thread'])['turns'][-1]['payload']


def test_restart_and_additive_upgrade_preserve_21_capsules_exactly(service):
    s = service; c = s.create_channel('Mission'); a = make(s, c); include(s, c, [a['id']]); enable(s, c)
    before = s.memory_context(c['id'], True)
    key, inbox, home, db_path = s.key, s.inbox, s.home, s.db_path
    s.close()
    with sqlite3.connect(db_path) as db:
        # Recreate a 2.1-only database while retaining all original m21 rows.
        db.execute('DROP TABLE m22_capsule_containers'); db.execute('DROP TABLE m22_containers')
        saved = db.execute('SELECT * FROM m21_capsules').fetchall()
    resumed = MessengerService(key, inbox, home)
    try:
        assert resumed.memory_context(c['id'], True) == before
        assert resumed.memory_get(a['id'])['container_id'] == ''
        with resumed._db() as db:
            assert [tuple(row) for row in db.execute('SELECT * FROM m21_capsules')] == saved
        g = group(resumed, c)
        resumed.memory_assign(a['id'], g['id'], 1)
    finally:
        resumed.close()
    again = MessengerService(key, inbox, home)
    try:
        assert again.memory_get(a['id'])['container_id'] == g['id']
        assert again.memory_container_get(g['id'])['capsule_count'] == 1
        assert again.memory_list(c['id'])['included_ids'] == []
    finally:
        again.close()
