"""Chef follow-up UI behavior and the actual browser review path."""
import json
from pathlib import Path
import shutil
import subprocess

import pytest

from tests.test_workspace20 import desktop
from tests.test_ui195 import browser


def test_production_review_ui_runtime():
    node=shutil.which('node')
    if not node:
        pytest.skip('Node is needed for shipped UI runtime checks.')
    result=subprocess.run([node,str(Path(__file__).with_name('chef_ui_runtime_checks.cjs'))],capture_output=True,text=True,timeout=20)
    assert result.returncode==0,result.stdout+result.stderr


def test_edit_proposed_note_and_history_browser(desktop,browser):
    service,_,base,_=desktop
    c=service.create_channel('Allowed')
    service.create_channel('Other Channel')
    grant=service.approval_grant_client('#1 Review client',tools=['propose_note','read_permitted_context'],channels=[c['id']],confirmed=True)
    p=service.approval_tool(grant['token'],'propose_note',{'channel_id':c['id'],'title':'#1 Original','text':'Original external proposal.','request_key':'browser-draft'})
    page=browser.new_page(viewport={'width':1280,'height':900},reduced_motion='reduce')
    page.goto(base);page.wait_for_function('() => (window.BraidDesktop?.getState())')
    page.locator('[data-message="proposal:'+p['id']+'"]').click()
    page.click('[data-review="approve"]');page.wait_for_selector('[data-review="open-draft"]')
    assert page.locator('#readingPane .handoff-step').count()==3
    page.click('[data-review="open-draft"]');page.wait_for_selector('#channelNoteDialog[open]')
    assert page.locator('#channelNoteText').evaluate('e=>!e.readOnly')
    page.fill('#channelNoteText','Human edited the proposal before review.')
    page.fill('#channelNoteTitle','#1 Human title')
    page.click('#saveChannelDraft');page.wait_for_function("() => (!document.querySelector('#channelNoteDialog').open)")
    assert service.get_note(p['id'])['text']=='Human edited the proposal before review.'
    assert service.approval_proposals()[0]['text']=='Original external proposal.'
    page.get_by_role('button',name='Review history',exact=True).click()
    page.locator('[data-message="proposal:'+p['id']+'"]').click()
    page.click('[data-review="open-draft"]');page.wait_for_selector('#channelNoteDialog[open]')
    page.click('#reviewChannelNote');page.wait_for_selector('#publishChannelNote:not([hidden])')
    assert page.locator('#channelNoteText').evaluate('e=>e.readOnly')
    assert service.get_note(p['id'])['review_token']
    page.get_by_role('button',name='Close channel note',exact=True).click()
    page.get_by_role('button',name='Connections and permissions',exact=True).click()
    page.locator('#mcpPermissions').evaluate('e=>e.open=true')
    page.get_by_text('Share selected context with one client',exact=True).click()
    page.select_option('#contextClient',grant['client']['id'])
    assert page.locator('#contextChannel option').evaluate_all('es=>es.map(e=>e.value)')==['',c['id']]
    page.get_by_text('Authorize a client',exact=True).click()
    assert page.locator('#mcpChannels input').first.is_visible()
    page.locator('#mcpChannels input').first.focus()
    page.evaluate("() => (window.dispatchEvent(new CustomEvent('braid:state',{detail:window.BraidDesktop.getState()})))")
    assert page.evaluate("() => (document.activeElement.matches('#mcpChannels input'))")
    page.fill('#mcpClientName','One-time credential fixture')
    page.click('#grantMcpClient');page.wait_for_selector('#mcpCredential:not([hidden])')
    assert page.locator('#mcpUrl').input_value()==base
    assert len(page.locator('#mcpToken').input_value())>=32
    page.close()


def test_cancel_and_acknowledge_browser(desktop,browser):
    service,_,base,_=desktop
    rig='e'*64
    with service._db() as db:
        db.execute('INSERT INTO contacts VALUES (?,?)',(rig,json.dumps({'id':rig,'name':'Stored test destination','capabilities':[]})))
    grant=service.approval_grant_client('Review fixture',tools=['propose_handoff'],rigs=[rig],confirmed=True)
    cancelled=service.approval_tool(grant['token'],'propose_handoff',{'rig_id':rig,'text':'Unsent handoff for cancellation.','request_key':'cancel-browser'})
    unknown=service.approval_tool(grant['token'],'propose_handoff',{'rig_id':rig,'text':'Ambiguous outcome fixture.','request_key':'unknown-browser'})
    with service._db() as db:
        db.execute("UPDATE ap20_requests SET state='outcome_unknown' WHERE id=?",(unknown['id'],))
    page=browser.new_page(viewport={'width':390,'height':844})
    page.goto(base);page.wait_for_function('() => (window.BraidDesktop?.getState())')
    page.locator('[data-message="proposal:'+cancelled['id']+'"]').click()
    page.click('[data-review="approve"]');page.wait_for_selector('[data-review="send"]')
    assert int(page.locator('#inboxCount').inner_text())>=1
    service.approval_revoke_client(grant['client']['id'],confirmed=True)
    page.click('[data-review="reject"]')
    page.wait_for_function("() => (document.querySelector('#readingPane').textContent.includes('Cancelled before sending'))")
    assert service.messages()==[]
    page.get_by_role('button',name='Back to Inbox',exact=True).click()
    page.locator('[data-message="proposal:'+unknown['id']+'"]').click()
    page.click('[data-review="acknowledge"]')
    page.wait_for_function("() => (document.querySelector('#readingPane').textContent.includes('Acknowledged and moved to history'))")
    assert 'Outcome unconfirmed' in page.locator('#readingPane').inner_text()
    assert 'may already have arrived' in page.locator('#readingPane').inner_text()
    assert page.locator('[data-review="send"]').count()==0
    service_state={p['id']:p for p in service.approval_proposals()}
    assert service_state[unknown['id']]['state']=='outcome_unknown'
    assert service_state[unknown['id']]['acknowledged']
    assert service_state[cancelled['id']]['state']=='cancelled'
    page.close()
