"""Desktop review, truthful graph, and existing Folio signoff boundaries."""
import json
import threading
import urllib.error
import urllib.request

import pytest
from playwright.sync_api import expect
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from braid_client.connections import connections_snapshot
from braid_client.messenger import MessengerService
from braid_client.messenger_http import MessengerHandler, MessengerHTTPServer
from folio.integration import FolioSurface
from folio.core import new_draft, block, review_digest, ConflictError
from tests.test_ui195 import live_ui, browser


@pytest.fixture
def desktop(tmp_path):
    service=MessengerService(Ed25519PrivateKey.generate(),tmp_path/'inbox',tmp_path/'home')
    server=MessengerHTTPServer(('127.0.0.1',0),MessengerHandler)
    server.messenger=service
    server.folio=FolioSurface(service,server.server_port)
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    base='http://127.0.0.1:'+str(server.server_port)
    def request(path,data=None,headers=None):
        h={'Content-Type':'application/json',**(headers or {})}
        req=urllib.request.Request(base+path,data=json.dumps(data).encode() if data is not None else None,headers=h)
        try:
            with urllib.request.urlopen(req,timeout=10) as response:return response.status,json.load(response)
        except urllib.error.HTTPError as error:return error.code,json.load(error)
    yield service,server,base,request
    server.shutdown();server.server_close();thread.join(3)


def test_one_rig_graph_is_useful_and_read_only(desktop,monkeypatch):
    s,server,_,request=desktop
    monkeypatch.setattr(s,'probe',lambda:pytest.fail('A graph read must not probe'))
    monkeypatch.setattr(s,'inference_models',lambda:pytest.fail('A graph read must not discover models'))
    c=s.create_channel('My AI')
    status,graph=request('/api/messenger/connections')
    assert status==200
    assert [n['kind'] for n in graph['nodes']]==['rig','channel']
    assert graph['edges'][0]['relation']=='Local Channel'
    assert len(s.channel_list())==1 and not s.messages()
    assert c['id'] in graph['nodes'][1]['id']


def test_graph_uses_only_permission_and_observed_status(desktop):
    s,server,_,request=desktop
    c=s.create_channel('My AI')
    s.save_inference_settings({'default_backend':'openai','model':'local-fixture','openai_api_key':'private-key-sentinel'})
    g=s.approval_grant_client('Client fixture',tools=['propose_note'],channels=[c['id']],confirmed=True)
    graph=connections_snapshot(s,server.folio)
    client=next(n for n in graph['nodes'] if n['kind']=='mcp_client')
    assert client['status']=='Authorized · session unobserved'
    assert next(n for n in graph['nodes'] if n['kind']=='model')['status']=='Selected · availability unchecked'
    assert 'private-key-sentinel' not in json.dumps(graph)
    assert g['token'] not in json.dumps(graph)
    assert s.csrf not in json.dumps(graph)
    assert str(s.home) not in json.dumps(graph)
    ids={n['id'] for n in graph['nodes']}
    assert all(e['source'] in ids and e['target'] in ids for e in graph['edges'])
    s.approval_revoke_client(g['client']['id'],confirmed=True)
    graph=connections_snapshot(s)
    assert next(n for n in graph['nodes'] if n['kind']=='mcp_client')['status']=='Revoked'
    assert not any(e['source']==client['id'] for e in graph['edges'])


def test_graph_labels_configured_models_and_suspended_scopes(desktop):
    s,_,_,_=desktop
    c=s.create_channel('My AI')
    peer='e'*64
    with s._db() as db:
        db.execute('INSERT INTO contacts VALUES (?,?)',(peer,json.dumps({'id':peer,'name':'Stored test contact','capabilities':['channels.v1']})))
    c=s.update_channel(c['id'],{'send_to':[peer],'receive_from':[peer],'paused':True},c['revision'])
    graph=connections_snapshot(s)
    assert 'Saved send scope · paused' in [e['relation'] for e in graph['edges']]
    c=s.update_channel(c['id'],{'archived':True},c['revision'])
    graph=connections_snapshot(s)
    assert 'Saved send scope · archived' in [e['relation'] for e in graph['edges']]
    assert 'Saved receive scope · archived' in [e['relation'] for e in graph['edges']]
    s.save_inference_settings({'default_backend':'ollama','model':'configured-ollama'})
    s.save_inference_settings({'default_backend':'openai','model':'selected-openai'})
    models={n['backend']:n for n in connections_snapshot(s)['nodes'] if n['kind']=='model'}
    assert models['ollama']['status']=='Configured · availability unchecked'
    assert models['openai']['status']=='Selected · availability unchecked'


def test_folio_output_relationship_requires_real_review_and_export(desktop):
    s,server,_,_=desktop
    store=server.folio.store
    draft=store.insert(new_draft('Reviewed publication',[block('human','Safe selected passage.')]))
    with pytest.raises(ConflictError):store.export(draft['id'])
    n=next(n for n in connections_snapshot(s,server.folio)['nodes'] if n['kind']=='folio')
    assert n['status']=='Awaiting human review'
    store.approve(draft['id'],review_digest(store.get(draft['id'])),True)
    exported=store.export(draft['id'])
    assert store.download(exported['id'])[1]
    n=next(n for n in connections_snapshot(s,server.folio)['nodes'] if n['kind']=='folio')
    assert n['status']=='Reviewed · ready to export · 1 local export(s)'
    assert 'public hosting unobserved' in connections_snapshot(s,server.folio)['edges'][-1]['relation']


def test_ui_approval_routes_require_csrf_and_human_confirmation(desktop):
    s,_,base,request=desktop
    data={'action':'grant-client','name':'Scoped client','tools':[],'confirmed':True}
    assert request('/api/messenger/approval',data)[0]==403
    assert request('/api/messenger/approval',data,{'X-Braid-CSRF':s.csrf,'Origin':'https://example.invalid'})[0]==403
    assert request('/api/messenger/approval',{**data,'confirmed':False},{'X-Braid-CSRF':s.csrf})[0]==400
    assert s.approval_clients()==[]
    status,g=request('/api/messenger/approval',data,{'X-Braid-CSRF':s.csrf})
    assert status==200 and g['client']['tools']==[]
    # MCP credential cannot approve its own proposal or acquire human authority.
    assert request('/api/messenger/approval',data,{'Authorization':'Bearer '+g['token']})[0]==403
    assert g['token'] not in json.dumps(s.snapshot())


def test_mcp_private_bridge_denies_browser_and_bad_frames(desktop):
    s,_,base,request=desktop
    g=s.approval_grant_client('Scoped',tools=['discover_authorized'],confirmed=True)
    h={'Authorization':'Bearer '+g['token']}
    assert request('/api/mcp/tools',{})[0]==403
    assert request('/api/mcp/tools',{}, {**h,'Origin':base})[0]==403
    assert request('/api/mcp/tools',{}, {**h,'Sec-Fetch-Site':'same-origin'})[0]==403
    assert request('/api/mcp/tools',{}, {**h,'Host':'evil.invalid'})[0]==403
    assert request('/api/mcp/invoke',{'tool':'publish','arguments':{}},h)[0]==403
    assert request('/api/mcp/invoke',{'tool':'discover_authorized','arguments':{},'extra':1},h)[0]==400
    assert request('/api/mcp/tools',{},h)==(200,{'tools':['discover_authorized']})


def test_review_inbox_connections_and_permissions_browser(live_ui,browser):
    base,s,_,_,_=live_ui
    c=s.create_channel('My AI')
    page=browser.new_page(viewport={'width':1280,'height':900},reduced_motion='reduce')
    errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
    page.goto(base);page.wait_for_function('() => (window.BraidDesktop?.getState())')
    page.click('#connectionsButton')
    assert page.locator('#connectionsListButton').get_attribute('aria-pressed')=='true'
    assert page.locator('#connectionsContent svg').count()==0
    assert page.locator('#mcpTools input:checked').count()==0
    assert page.locator('#mcpTools input').count()==5
    page.locator('#mcpPermissions').evaluate('e=>e.open=true')
    page.get_by_text('Authorize a client',exact=True).click()
    page.fill('#mcpClientName','UI client')
    page.check('[data-grant="tool"][value="propose_note"]')
    page.check('[data-grant="tool"][value="request_status"]')
    page.check('[data-grant="channel"]')
    page.click('#grantMcpClient');page.wait_for_selector('#mcpCredential:not([hidden])')
    token=page.locator('#mcpToken').input_value()
    p=s.approval_tool(token,'propose_note',{'channel_id':c['id'],'text':'<img src=x onerror=alert(1)> Exact untrusted text.','request_key':'ui-note'})
    page.click('#connectionsGraphButton')
    assert page.locator('#connectionsContent svg [data-node]').count()>=3
    page.locator('#connectionsContent svg [data-node]').first.focus()
    page.keyboard.press('Enter')
    assert page.locator('#nodeDetail').inner_text()
    for width in (320,390,768,1280):
        page.set_viewport_size({'width':width,'height':844})
        assert page.evaluate('() => (document.documentElement.scrollWidth<=innerWidth)'),width
    page.click('#connectionsClose')
    expect(page.locator('#mcpToken')).to_have_value('')
    page.evaluate('() => (window.BraidDesktop.refresh())')
    page.locator('[data-message="proposal:'+p['id']+'"]').click()
    assert page.locator('.message-content').inner_text().startswith('<img')
    assert page.locator('#readingPane img').count()==0
    page.click('[data-review="approve"]')
    page.wait_for_selector('[data-review="open-draft"]')
    assert s.get_note(p['id'])['state']=='draft' and s.messages()==[]
    page.click('[data-review="open-draft"]')
    page.wait_for_selector('#channelNoteDialog[open]')
    assert page.locator('#channelNoteText').input_value().endswith('Exact untrusted text.')
    assert not errors,errors
    page.close()
