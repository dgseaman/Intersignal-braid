"""Local human HTTP contracts for Chef's review lifecycle and note edits."""
import json

from tests.test_workspace20 import desktop
from tests.test_v1_7_0a6_channels import pair, route, linked


def test_cancel_and_history_routes_keep_human_authority_and_never_send(desktop):
    service,_,_,request=desktop
    rig='e'*64
    with service._db() as db:
        db.execute('INSERT INTO contacts VALUES (?,?)',(rig,json.dumps({'id':rig,'name':'Stored test rig'})))
    grant=service.approval_grant_client('Test client',tools=['propose_handoff'],rigs=[rig],confirmed=True)
    p=service.approval_tool(grant['token'],'propose_handoff',{'rig_id':rig,'text':'Do not send this fixture.','request_key':'cancel-http'})
    h={'X-Braid-CSRF':service.csrf}
    assert request('/api/messenger/approval',{'action':'review','id':p['id'],'decision':'approve','confirmed':True},h)[1]['state']=='approved'
    service.approval_revoke_client(grant['client']['id'],confirmed=True)
    action={'action':'review','id':p['id'],'decision':'reject','confirmed':True}
    assert request('/api/messenger/approval',action)[0]==403
    status,cancelled=request('/api/messenger/approval',action,h)
    assert status==200 and cancelled['state']=='cancelled'
    status,history=request('/api/messenger/approval',{'action':'history','limit':1},h)
    assert status==200 and history['proposals'][0]['id']==p['id']
    assert request('/api/messenger/approval',{'action':'history','limit':0},h)[0]==400
    assert request('/api/messenger/approval',{'action':'history','before':True},h)[0]==400
    assert service.delivery_states()==[] and service.messages()==[]


def test_acknowledge_route_preserves_unknown_state_and_receipt(desktop):
    service,_,_,request=desktop
    c=service.create_channel('History')
    grant=service.approval_grant_client('Test client',tools=['propose_note'],channels=[c['id']],confirmed=True)
    p=service.approval_tool(grant['token'],'propose_note',{'channel_id':c['id'],'text':'Review only.','request_key':'unknown-http'})
    with service._db() as db:
        db.execute("UPDATE ap20_requests SET state='outcome_unknown',delivery=? WHERE id=?",(json.dumps({'stage':'outcome_unknown'}),p['id']))
    h={'X-Braid-CSRF':service.csrf}
    action={'action':'acknowledge','id':p['id'],'confirmed':True}
    assert request('/api/messenger/approval',{**action,'confirmed':False},h)[0]==400
    assert request('/api/messenger/approval',action,{'Authorization':'Bearer '+grant['token']})[0]==403
    status,ack=request('/api/messenger/approval',action,h)
    assert status==200 and ack['state']=='outcome_unknown' and ack['acknowledged'] and ack['archived']
    assert ack['delivery']=={'stage':'outcome_unknown'}
    assert request('/api/messenger/approval',{'action':'archive','id':p['id'],'archived':False,'confirmed':True},h)[1]['acknowledged']
    assert service.messages()==[]


def test_channel_edit_review_and_publish_http_bind_human_revision(desktop):
    service,_,_,request=desktop
    c=service.create_channel('Editable notes')
    grant=service.approval_grant_client('Test client',tools=['propose_note'],channels=[c['id']],confirmed=True)
    p=service.approval_tool(grant['token'],'propose_note',{'channel_id':c['id'],'text':'Original external text.','request_key':'edit-http'})
    service.approval_review(p['id'],'approve',confirmed=True)
    h={'X-Braid-CSRF':service.csrf}
    edit={'action':'update-draft','note_id':p['id'],'text':'Human corrected text.','title':'#1 Priority','expected_revision':1}
    assert request('/api/messenger/channel',edit)[0]==403
    status,note=request('/api/messenger/channel',edit,h)
    assert status==200 and note['draft_revision']==2 and note['title']=='#1 Priority'
    assert request('/api/messenger/channel',edit,h)[0]==400
    status,frozen=request('/api/messenger/channel',{'action':'review-draft','note_id':p['id'],'expected_revision':2,'expected_channel_revision':c['revision']},h)
    assert status==200 and frozen['review_token']
    assert request('/api/messenger/channel',{**edit,'expected_revision':2},h)[0]==400
    # Publish is queued by the real facade. A wrong review token must fail before
    # preparing a frame, connecting to a model, or creating an outgoing message.
    status,job=request('/api/messenger/channel',{'action':'publish','note_id':p['id'],'confirmed':True,'review_token':'wrong-token'},h)
    assert status==200
    import time
    for _ in range(50):
        _,result=request('/api/messenger/job?id='+job['job_id'])
        if result['status'] in ('done','error'):break
        time.sleep(.02)
    assert result['status']=='error'
    assert service.get_note(p['id'])['text']=='Human corrected text.'
    assert service.messages()==[] and service.delivery_states()==[]


def test_human_corrected_mcp_note_uses_real_signed_delivery(pair):
    a,b,_,channel=linked(pair)
    b.start_listener()
    grant=a.approval_grant_client('External fixture',tools=['propose_note','request_status'],channels=[channel['id']],confirmed=True)
    proposal=a.approval_tool(grant['token'],'propose_note',{'channel_id':channel['id'],'text':'Original external draft must be corrected.','request_key':'real-edited-delivery'})
    draft=a.approval_review(proposal['id'],'approve',confirmed=True)
    corrected='Human corrected: ship amber on Tuesday.'
    note=a.update_note_draft(draft['note_id'],corrected,'#1 Human correction',1)
    assert a.messages()==[] and b.messages()==[]
    frozen=a.review_note_draft(note['id'],note['draft_revision'],channel['revision'])
    assert frozen['review_destinations']==[b.fingerprint]
    assert a.messages()==[] and b.messages()==[]
    result=a.publish_note(note['id'],confirmed=True,review_token=frozen['review_token'])
    assert result['state']=='shared'
    assert result['payload']['outcomes'][0]['stage']=='indexed'
    assert b.messages()[0]['text']==corrected
    assert corrected in b.channel_view(channel['id'])['objects'][0]['text']
    status=a.approval_tool(grant['token'],'request_status',{'request_id':proposal['id']})
    assert status['state']=='note_shared' and status['note_state']=='shared'
    original=next(p for p in a.approval_proposals() if p['id']==proposal['id'])
    assert original['text']=='Original external draft must be corrected.'
    assert all(step['label'] not in ('Sent','Received','Accepted') for step in original['handoff_steps'])
