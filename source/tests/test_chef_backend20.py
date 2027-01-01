"""Chef review regressions: recoverable review queues and editable safe drafts."""
import hashlib
import json
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import pytest

from tests.test_approval_inbox20 import service, grant, proposed, stored_contact_fixture


def handoff(s, key='handoff'):
    rig = stored_contact_fixture(s)
    g = grant(s, rigs=[rig])
    p = s.approval_tool(g['token'], 'propose_handoff', {'rig_id':rig, 'text':'Exact reviewed handoff.', 'request_key':key})
    s.approval_review(p['id'], 'approve', confirmed=True)
    return rig, g, p


@pytest.mark.parametrize('revoke', ['client', 'rig'])
def test_unsent_approved_handoff_can_cancel_after_revocation(service, monkeypatch, revoke):
    s=service
    rig,g,p=handoff(s)
    send=Mock(side_effect=AssertionError('Cancellation must never send'))
    monkeypatch.setattr(s,'send',send)
    if revoke=='client':
        s.approval_revoke_client(g['client']['id'],confirmed=True)
    else:
        with s._db() as db:db.execute('DELETE FROM contacts WHERE id=?',(rig,))
    with pytest.raises(ValueError):s.approval_send(p['id'],confirmed=True)
    result=s.approval_review(p['id'],'reject',confirmed=True)
    assert result['state']=='cancelled'
    assert result['events'][-1]['event']=='cancelled'
    assert s.approval_review(p['id'],'reject',confirmed=True)['state']=='cancelled'
    with pytest.raises(ValueError):s.approval_send(p['id'],confirmed=True)
    send.assert_not_called()


@pytest.mark.parametrize('outcome',['outcome_unknown','failed','draft_failed','delivery_rejected'])
def test_acknowledgement_preserves_outcome_evidence_and_cannot_retry(service,outcome):
    s=service
    _,g,p=handoff(s)
    delivery={'stage':outcome,'transport_confirmed':False,'chat_availability':'unobserved_receiver_permission'}
    with s._db() as db:
        db.execute('UPDATE ap20_requests SET state=?,delivery=? WHERE id=?',(outcome,json.dumps(delivery),p['id']))
    with pytest.raises(ValueError):s.approval_acknowledge(p['id'])
    result=s.approval_acknowledge(p['id'],confirmed=True)
    assert result['state']==outcome and result['delivery']==delivery
    assert result['acknowledged'] and result['archived']
    assert result['events'][-1]['event']=='acknowledged'
    again=s.approval_acknowledge(p['id'],confirmed=True)
    assert len(again['events'])==len(result['events'])
    restored=s.approval_archive(p['id'],archived=False,confirmed=True)
    assert not restored['archived'] and restored['acknowledged'] and restored['state']==outcome
    assert p['id'] in {item['id'] for item in s.approval_history()['proposals']}
    with pytest.raises(ValueError):s.approval_send(p['id'],confirmed=True)
    own=s.approval_tool(g['token'],'request_status',{'request_id':p['id']})
    assert own['delivery']==delivery and own['acknowledged']


def test_archive_rejects_active_and_unacknowledged_ambiguous_requests(service):
    s=service
    _,_,p=handoff(s)
    for status in ('awaiting_approval','approved','sending','preparing_draft','outcome_unknown'):
        with s._db() as db:db.execute('UPDATE ap20_requests SET state=? WHERE id=?',(status,p['id']))
        with pytest.raises(ValueError):s.approval_archive(p['id'],confirmed=True)
    with s._db() as db:db.execute("UPDATE ap20_requests SET state='accepted' WHERE id=?",(p['id'],))
    with pytest.raises(ValueError):s.approval_archive(p['id'],confirmed=False)
    archived=s.approval_archive(p['id'],confirmed=True)
    assert archived['archived'] and archived['state']=='accepted'
    assert not s.approval_archive(p['id'],archived=False,confirmed=True)['archived']


def test_acknowledgement_releases_ambiguous_active_capacity_without_deleting_history(service):
    s=service
    c=s.create_channel('Queue')
    g=grant(s,channels=[c['id']])
    with s._db() as db:
        for i in range(500):
            ident=uuid.uuid4().hex
            db.execute('INSERT INTO ap20_requests(id,client,request_key,material_hash,kind,target,title,text,state,created,updated) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                       (ident,g['client']['id'],'old-'+str(i),'f'*64,'handoff','e'*64,'Ambiguous','Retained text.','outcome_unknown',time.time(),time.time()))
    with pytest.raises(ValueError,match='limit'):proposed(s,g['token'],c['id'])
    s.approval_acknowledge(ident,confirmed=True)
    assert proposed(s,g['token'],c['id'])['state']=='awaiting_approval'
    with s._db() as db:assert db.execute('SELECT COUNT(*) FROM ap20_requests').fetchone()[0]==501


def test_history_pages_find_old_records_omitted_from_live_snapshot(service):
    s=service
    c=s.create_channel('History')
    g=grant(s,channels=[c['id']])
    old=proposed(s,g['token'],c['id'])
    s.approval_review(old['id'],'reject',confirmed=True)
    with s._db() as db:
        for i in range(510):
            ident=uuid.uuid4().hex
            db.execute('INSERT INTO ap20_requests(id,client,request_key,material_hash,kind,target,title,text,state,created,updated) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                       (ident,g['client']['id'],'completed-'+str(i),'f'*64,'note',c['id'],'Done','Retained text.','rejected',time.time()+i,time.time()+i))
    assert old['id'] not in {p['id'] for p in s.approval_proposals()}
    seen=[];cursor=None
    while True:
        page=s.approval_history(limit=100,before=cursor)
        seen.extend(p['id'] for p in page['proposals'])
        cursor=page['next_cursor']
        if cursor is None:break
    assert len(seen)==len(set(seen))==511 and old['id'] in seen
    for kwargs in ({'limit':0},{'limit':201},{'before':True},{'before':-1},{'before':2**64}):
        with pytest.raises(ValueError):s.approval_history(**kwargs)


def test_client_revocation_cascades_context_and_general_labels_keep_hash(service):
    s=service
    c=s.create_channel('#Channel','#Description')
    # v1 signed Channel descriptors keep 1.9.5 canonicalization for old peers.
    assert c['descriptor']['name']=='Channel' and c['descriptor']['description']=='Description'
    g=s.approval_grant_client('#1 Client',tools=['read_permitted_context','propose_note'],channels=[c['id']],confirmed=True)
    ctx=s.approval_grant_context(g['client']['id'],c['id'],'#1 Excerpt','Selected text.',confirmed=True)
    p=s.approval_tool(g['token'],'propose_note',{'channel_id':c['id'],'title':'#1 Priority','text':'Review this.','request_key':'hash-label'})
    assert g['client']['name']=='#1 Client' and ctx['title']=='#1 Excerpt' and p['title']=='#1 Priority'
    s.approval_revoke_client(g['client']['id'],confirmed=True)
    assert next(x for x in s.approval_contexts() if x['id']==ctx['id'])['revoked']
    with pytest.raises(PermissionError):s.approval_tool(g['token'],'read_permitted_context',{'context_id':ctx['id']})


def approved_note(s):
    c=s.create_channel('Notes')
    g=grant(s,channels=[c['id']])
    p=proposed(s,g['token'],c['id'])
    approved=s.approval_review(p['id'],'approve',confirmed=True)
    return c,g,p,s.get_note(approved['note_id'])


def test_proposed_draft_edits_are_revision_guarded_without_changing_original_proposal(service):
    s=service
    c,g,p,n=approved_note(s)
    assert [x['label'] for x in s.approval_proposals()[0]['handoff_steps']]==['Proposed','Awaiting approval','Local draft']
    changed=s.update_note_draft(n['id'],'Human corrected this.','#1 Human title',n['draft_revision'])
    assert changed['draft_revision']==2 and changed['title']=='#1 Human title'
    assert changed['payload']['extension']['content_sha256']==hashlib.sha256(b'Human corrected this.').hexdigest()
    with pytest.raises(ValueError,match='changed'):s.update_note_draft(n['id'],'Stale edit.','Stale',1)
    with pytest.raises(ValueError):s.new_note(c['id'],'Mutated existing identity',note_id=n['id'])
    result=next(x for x in s.approval_proposals() if x['id']==p['id'])
    assert result['text']=='A model proposed this exact note.'
    assert s.get_note(n['id'])['text']=='Human corrected this.'
    with pytest.raises(ValueError,match='Review'):s.publish_note(n['id'],confirmed=True)


def test_draft_freeze_binds_exact_content_revision_and_channel_destinations(service,monkeypatch):
    s=service
    c,_,_,n=approved_note(s)
    revised=s.update_note_draft(n['id'],'Corrected note.','Human note',1)
    frozen=s.review_note_draft(n['id'],revised['draft_revision'],c['revision'])
    assert frozen['review_token'] and frozen['review_destinations']==[]
    with pytest.raises(ValueError,match='frozen'):s.update_note_draft(n['id'],'Late edit.','Late',2)
    with pytest.raises(ValueError,match='reviewed'):s.publish_note(n['id'],confirmed=True)
    with pytest.raises(ValueError):s.publish_note(n['id'],confirmed=True,review_token='wrong-token')
    c=s.update_channel(c['id'],{'use_in_chat':True},c['revision'])
    commit=Mock(return_value={'phase_b_committed':True})
    monkeypatch.setattr(s,'_local_channel_commit',commit)
    with pytest.raises(ValueError,match='permissions changed'):s.publish_note(n['id'],confirmed=True,review_token=frozen['review_token'])
    commit.assert_not_called()
    reviewed=s.review_note_draft(n['id'],2,c['revision'])
    assert reviewed['review_token']!=frozen['review_token']
    assert s.publish_note(n['id'],confirmed=True,review_token=reviewed['review_token'])['state']=='local'
    assert commit.call_args.args[0]['text']=='Corrected note.'


def test_concurrent_draft_edits_cannot_overwrite_same_revision(service):
    s=service
    _,_,_,n=approved_note(s)
    def edit(i):
        try:return s.update_note_draft(n['id'],'Edit '+str(i),'Human edit',1)
        except ValueError:return None
    with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(edit,range(2)))
    assert sum(r is not None for r in results)==1
    assert s.get_note(n['id'])['draft_revision']==2


@pytest.mark.parametrize('note_state,expected',[('discarded','draft_discarded'),('local','note_local'),('shared','note_shared'),('attention','note_attention'),('sending','note_sending')])
def test_proposal_presentation_tracks_actual_note_state_without_fabricated_events(service,note_state,expected):
    s=service
    _,g,p,n=approved_note(s)
    before=s.approval_tool(g['token'],'request_status',{'request_id':p['id']})
    if note_state=='discarded':s.discard_note(n['id'])
    else:s._save_note_result(n['id'],note_state,n['payload'])
    result=s.approval_tool(g['token'],'request_status',{'request_id':p['id']})
    assert result['state']==expected and result['approval_state']=='approved_draft' and result['note_state']==note_state
    assert result['events']==before['events']
    if note_state in ('attention','sending'):
        with pytest.raises(ValueError):s.approval_archive(p['id'],confirmed=True)
    if note_state=='attention':
        acknowledged=s.approval_acknowledge(p['id'],confirmed=True)
        assert acknowledged['state']=='note_attention' and acknowledged['acknowledged']
