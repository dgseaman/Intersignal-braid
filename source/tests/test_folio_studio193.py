"""Publication boundary and studio tests using real local Folio routes."""
import copy
import io
import json
import zipfile
import pytest
from folio.core import (block, new_draft, privacy_scan, public_body, publication_state,
                        review_digest, render_html, ConflictError)
from folio.sensitive import scan_text, highlighted_text
from folio.integration import IntegratedStore
from tests.test_archangel_folio192 import app, decoded


@pytest.mark.parametrize('text,kind',[
    ('/Users/demo/private.txt','Local path'),('/etc/private/config','Local path'),
    (r'C:\Users\Demo\secret.txt','Local path'),(r'\\rig.local\private\note','Local path'),
    ('10.2.3.4','Private/internal IP'),('172.16.1.2','Private/internal IP'),
    ('192.168.5.6','Private/internal IP'),('127.0.0.1','Private/internal IP'),
    ('The rig is at 192.168.5.6.','Private/internal IP'),
    ('fd12:3456::1','Private/internal IP'),('fe80::1234','Private/internal IP'),
    ('sk-proj-0123456789abcdef0123456789','Possible credential'),
    ('ghp_0123456789abcdef0123456789','Possible credential'),
    ('api_key="sensitive-example"','Possible credential'),
    ('demo-rig.local','Machine hostname'),('hostname=demo-rig','Machine hostname'),
    ('The rig is demo-rig.local.','Machine hostname'),
])
def test_sensitive_patterns_are_local_advisories(text,kind):
    findings=scan_text(text)
    assert any(f['kind']==kind for f in findings)
    assert '<mark ' in highlighted_text(text)


def test_ranges_escaping_invalid_ips_and_bounded_scan():
    text='😺 <img src=x onerror=alert(1)> /Users/demo/private & token=EXAMPLE'
    for finding in scan_text(text):
        assert text[finding['start']:finding['end']].startswith(finding['excerpt'])
    marked=highlighted_text(text)
    assert '<img' not in marked and '&lt;img' in marked and '&amp;' in marked
    assert scan_text('999.999.999.999')==[]
    # Long punctuated source text must not trigger unbounded hostname/email
    # backtracking while the local studio scans a permitted 80 KB passage.
    assert scan_text('a-'*40000)==[]
    assert len(scan_text(' '.join('token=example'+str(i) for i in range(1000))))<=100


def test_state_transitions_revert_and_private_edits(tmp_path):
    store=IntegratedStore(tmp_path/'folio')
    source=block('human','/Users/demo/private.txt');source['text']='A reviewed public passage.'
    d=store.insert(new_draft('Studio article',[source]))
    assert publication_state(d)['state']=='draft'
    d=store.approve(d['id'],review_digest(d),True)
    assert publication_state(d)['state']=='approved'
    edition=store.export(d['id']);old_archive=store.download(edition['id'])[1]
    d=store.get(d['id']);assert publication_state(d)['state']=='published'
    original=copy.deepcopy(d)
    d['blocks'][0]['text']='A revised public passage.'
    d=store.save(d['id'],d)
    assert d['approved_digest'] is None and publication_state(d)['state']=='local_changes'
    with pytest.raises(ConflictError):store.export(d['id'])
    d=store.approve(d['id'],review_digest(d),True)
    assert publication_state(d)['state']=='approved'
    second=store.export(d['id']);assert second['id']!=edition['id']
    assert store.download(edition['id'])[1]==old_archive
    d=store.get(d['id']);d['blocks'][0]['text']=original['blocks'][0]['text']
    d=store.save(d['id'],d)
    # Matching a historical edition must not claim the latest bundle matches.
    assert not publication_state(d)['matches_export']
    d=store.approve(d['id'],review_digest(d),True);third=store.export(d['id'])
    assert third['edition_number']==3
    d=store.get(d['id']);d['blocks'][0]['original']='forged source'
    d=store.save(d['id'],d)
    assert d['blocks'][0]['original']=='/Users/demo/private.txt'
    assert publication_state(d)['state']=='published'
    assert store.export(d['id'])['id']==third['id']


def test_exclusion_clears_capsule_and_public_warnings(tmp_path):
    store=IntegratedStore(tmp_path/'folio')
    private=block('human','api_key=EXCLUDED_PRIVATE_SENTINEL');public=block('ai','Safe answer.')
    d=new_draft('Selected article',[private,public]);d['capsule']['enabled']=True
    d['capsule']['passage_ids']=[private['id'],public['id']]
    d=store.insert(d);d['blocks'][0]['include']=False;d=store.save(d['id'],d)
    assert d['capsule']['passage_ids']==[public['id']]
    assert privacy_scan(d)==[]
    d=store.approve(d['id'],review_digest(d),True);record=store.export(d['id'])
    archive=store.download(record['id'])[1]
    with zipfile.ZipFile(io.BytesIO(archive)) as z:
        for name in z.namelist():
            assert b'EXCLUDED_PRIVATE_SENTINEL' not in z.read(name)
            assert b'sensitive-warning' not in z.read(name)
    # Editing an excluded passage preserves the public digest and approval.
    d=store.get(d['id']);d['blocks'][0]['text']='token=CHANGED_EXCLUDED';d=store.save(d['id'],d)
    assert publication_state(d)['state']=='published'
    assert d['blocks'][0]['original']==private['original']
    d['blocks'][0]['include']=True;d=store.save(d['id'],d)
    assert publication_state(d)['state']=='local_changes'
    assert private['id'] not in d['capsule']['passage_ids']


def test_preview_marks_never_enter_public_exports():
    d=new_draft('host=demo-rig',[block('note','/Users/demo/private.txt')])
    d['subtitle']='api_key=VISIBLE_EXAMPLE';d['author']='rig.local'
    d['introduction']='10.1.2.3';d['conclusion']='fd12::1';d['sources']='localhost'
    e={'body':public_body(d),'content_sha256':review_digest(d),'edition_number':1,'published_at':'local'}
    assert render_html(e,preview=True,warnings=True).count('<mark ')>=7
    assert '<mark ' not in render_html(e,preview=True)
    assert 'sensitive-warning' not in render_html(e,warnings=True)


def test_authenticated_studio_and_publication_routes(app):
    server,call,_=app;token=server.folio.token
    private=block('human','api_key=PRIVATE_ORIGINAL_SENTINEL');private['text']='A safe public excerpt.'
    d=server.folio.store.insert(new_draft('Local studio',[private]))
    assert decoded(call,'/folio/api/studio-preview',{'id':d['id']})[0]==401
    assert decoded(call,'/folio/api/publication-state?id='+d['id'])[0]==401
    status,studio=decoded(call,'/folio/api/studio-preview',{'id':d['id']},token=token)
    assert status==200 and '<mark ' in studio['originals'][0]['html']
    assert studio['findings']==[]
    assert 'PRIVATE_ORIGINAL_SENTINEL' not in studio['html']
    assert 'PRIVATE_ORIGINAL_SENTINEL' not in studio['warning_html']
    status,preview=decoded(call,'/folio/api/preview',{'id':d['id']},token=token)
    assert status==200 and 'PRIVATE_ORIGINAL_SENTINEL' not in json.dumps(preview)
    status,state=decoded(call,'/folio/api/publication-state?id='+d['id'],token=token)
    assert status==200 and state['state']=='draft' and state['hosting_verified'] is False
    server.folio.store.approve(d['id'],review_digest(d),True);server.folio.store.export(d['id'])
    assert decoded(call,'/folio/api/publication-state?id='+d['id'],token=token)[1]['state']=='published'
    d=server.folio.store.get(d['id']);d['title']='A newer article';server.folio.store.save(d['id'],d)
    # A preview from before the change cannot authorize this new publication.
    assert decoded(call,'/folio/api/approve',{'id':d['id'],'digest':preview['digest'],'confirmed':True},token=token)[0]==409
