"""1.9.5 public boundaries, rendering, migration, and real HTTP routes."""
import base64
import copy
import io
import json
import re
import struct
import zipfile
import zlib
from html.parser import HTMLParser
import pytest
from folio.core import (new_draft, block, public_body, review_digest, render_html,
                        import_document, ValidationError, ConflictError, publication_state)
from folio.demo import sample_draft
from folio.integration import IntegratedStore
from folio.publication import clean_png
from braid_client.handoff_status import handoff_status
from tests.test_archangel_folio192 import app, decoded


def exported(store,d):
    d=store.insert(d);store.approve(d['id'],review_digest(d),True)
    r=store.export(d['id']);return store.get(d['id']),r,store.download(r['id'])[1]


def test_demo_is_harmless_and_can_export_without_model_or_peer(tmp_path):
    store=IntegratedStore(tmp_path);d,r,raw=exported(store,sample_draft())
    assert publication_state(d)['state']=='published'
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        html=z.read('index.html').decode();body=json.loads(z.read('edition.json'))['body']
        assert '<table>' in html and '<blockquote>' in html and '<pre><code>' in html
        assert 'In this edition' in html and 'Fictional assistant' in html
        assert 'choose a picnic blanket' not in str(body)
        assert len([n for n in z.namelist() if n.startswith('assets/')])==1
        assert 'data:image' not in html and 'assets/' in html
        assert '<script' not in html and 'No model was called' in html
        assert 'private_source' not in str(body) and 'original' not in body
        assert '| Herb |' in z.read('publication.md').decode()


@pytest.mark.parametrize('key,value',[
    ('layout','retro'),('html_profile','classic'),('text_format','plain'),
    ('description','A public summary'),('license','CC BY 4.0'),('contents',False),
    ('related',[{'title':'Another edition','url':'https://example.org/edition/','description':'A reviewed summary'}])])
def test_every_public_presentation_change_requires_fresh_approval(tmp_path,key,value):
    store=IntegratedStore(tmp_path);d,old,raw=exported(store,sample_draft())
    d[key]=value;d=store.save(d['id'],d)
    assert d['approved_digest'] is None
    with pytest.raises(ConflictError):store.export(d['id'])
    store.approve(d['id'],review_digest(d),True);new=store.export(d['id'])
    assert new['id']!=old['id'] and store.download(old['id'])[1]==raw


def test_legacy_default_body_digest_remains_stable(tmp_path):
    d=new_draft('Old article',[block('note','Unformatted text')]);body=public_body(d)
    assert set(body)=={'title','subtitle','author','kind','introduction','passages','conclusion','sources'}
    store=IntegratedStore(tmp_path);d,r,raw=exported(store,d);sha=review_digest(d)
    d=store.save(d['id'],d)
    assert review_digest(d)==sha and d['approved_digest']==sha
    assert store.export(d['id'])['id']==r['id']


def test_excluded_and_unused_images_and_metadata_cannot_escape(tmp_path):
    d=sample_draft();image=next(b for b in d['blocks'] if 'asset:' in b['text']);image['include']=False
    private_id='f'*32;d['assets'][private_id]=copy.deepcopy(next(iter(d['assets'].values())))
    store=IntegratedStore(tmp_path);d,r,raw=exported(store,d)
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        assert not any(n.startswith('assets/') for n in z.namelist())
        assert 'assets' not in json.loads(z.read('edition.json'))['body']
    # Unused attachments are a private editor choice and keep approval intact.
    d['assets'].pop(private_id);d=store.save(d['id'],d)
    assert publication_state(d)['state']=='published'


def test_png_strips_ancillary_metadata_and_rejects_corruption():
    png=base64.b64decode(next(iter(sample_draft()['assets'].values()))['data'])
    kind=b'tEXt';data=b'PRIVATE_METADATA_SENTINEL';chunk=struct.pack('>I',len(data))+kind+data+struct.pack('>I',zlib.crc32(kind+data))
    cleaned=base64.b64decode(clean_png(base64.b64encode(png[:33]+chunk+png[33:]).decode()))
    assert b'PRIVATE_METADATA_SENTINEL' not in cleaned
    assert cleaned==png
    with pytest.raises(ValidationError):clean_png(base64.b64encode(png[:-3]+b'bad').decode())
    with pytest.raises(ValidationError):clean_png('data:image/png;base64,AAAA')


def test_safe_rich_text_and_anchors_do_not_execute_or_fetch(tmp_path):
    d=sample_draft();d['blocks'][0]['text']='# A heading\n\n<script>alert(1)</script>\n\n[x](javascript:alert)\n![remote](https://example.org/a.png)\n\n# A heading'
    d,r,raw=exported(IntegratedStore(tmp_path),d)
    with zipfile.ZipFile(io.BytesIO(raw)) as z:html=z.read('index.html').decode()
    assert '<script>' not in html and '&lt;script&gt;' in html
    assert 'href="javascript:' not in html and 'src="https://example.org' not in html
    ids=re.findall(r'<h[234] id="([^"]+)"',html)
    assert len(ids)==len(set(ids))
    assert all('href="#'+i+'"' in html for i in ids)


def test_classic_export_has_a_conservative_html4_vocabulary(tmp_path):
    d=sample_draft();d.update(html_profile='classic',layout='retro',license='CC BY 4.0',related=[dict(title='Earlier edition',url='https://example.org/earlier',description='A public link')])
    d,r,raw=exported(IntegratedStore(tmp_path),d)
    with zipfile.ZipFile(io.BytesIO(raw)) as z:html=z.read('index.html').decode()
    assert 'HTML 4.01' in html
    allowed={'html','head','meta','title','style','body','div','span','h1','h2','h3','h4','p','a','ul','ol','li','blockquote','pre','code','strong','em','br','img','table','thead','tbody','tr','th','td'}
    class Parser(HTMLParser):
        def handle_starttag(self,tag,attrs):
            assert tag in allowed
            assert all(k not in ('download','property','role','referrerpolicy') and not k.startswith('aria-') for k,v in attrs)
    Parser().feed(html)
    css=re.search('<style[^>]*>(.*?)</style>',html,re.S).group(1)
    assert not re.search(r'clamp\(|var\(|grid|flex|border-radius|system-ui|rem\b|vw\b|overflow-wrap',css)
    assert '<script' not in html and 'Content-Security-Policy' not in html
    assert 'Related editions' in html and 'CC BY 4.0' in html


def test_missing_images_and_incomplete_related_links_block_approval(tmp_path):
    store=IntegratedStore(tmp_path);d=sample_draft();d['assets']={};d=store.insert(d)
    with pytest.raises(ValidationError,match='image'):store.approve(d['id'],review_digest(d),True)
    d=sample_draft();d['related']=[dict(title='Draft choice',url='',description='')];d=store.insert(d)
    with pytest.raises(ValidationError,match='URL'):store.approve(d['id'],review_digest(d),True)


def test_classic_rejects_external_connection_dependency(tmp_path):
    d=sample_draft();d['html_profile']='classic';d['connection']['enabled']=True
    with pytest.raises(ValidationError,match='Classic'):IntegratedStore(tmp_path).insert(d)


def test_saved_edition_import_preserves_reviewed_assets_but_needs_approval(tmp_path):
    store=IntegratedStore(tmp_path/'a');d,r,raw=exported(store,sample_draft())
    with zipfile.ZipFile(io.BytesIO(raw)) as z:content=z.read('edition.json').decode()
    imported=import_document(content,'edition.json')
    assert imported['approved_digest'] is None and imported['text_format']=='markdown'
    assert imported['assets']==public_body(d)['assets'] and imported['parent']['content_sha256']==r['content_sha256']
    next_store=IntegratedStore(tmp_path/'b');exported(next_store,imported)


def test_related_candidates_only_use_immutable_export_snapshots(tmp_path):
    store=IntegratedStore(tmp_path);d,r,raw=exported(store,sample_draft())
    title=d['title'];d['title']='PRIVATE_UNEXPORTED_TITLE';store.save(d['id'],d)
    store.insert(new_draft('ANOTHER_PRIVATE_TITLE'))
    items=store.related_candidates()
    assert items[0]['title']==title and 'PRIVATE_' not in json.dumps(items)


def test_live_demo_preview_and_authentication_routes(app):
    server,call,_=app;token=server.folio.token
    assert decoded(call,'/folio/api/related-candidates')[0]==401
    status,d=decoded(call,'/folio/api/sample',{},token=token);assert status==200
    status,p=decoded(call,'/folio/api/preview',{'id':d['id']},token=token)
    assert status==200 and '<table>' in p['html'] and 'print_html' in p
    assert 'choose a picnic blanket' not in p['public_json']
    assert decoded(call,'/folio/api/export',{'id':d['id']},token=token)[0]==409
    assert decoded(call,'/folio/api/approve',{'id':d['id'],'digest':p['digest'],'confirmed':True},token=token)[0]==200
    assert decoded(call,'/folio/api/export',{'id':d['id']},token=token)[0]==200
    assert decoded(call,'/folio/api/related-candidates',token=token)[1][0]['title']==d['title']


@pytest.mark.parametrize('stage',['queued','sending','outcome_unknown','failed','rejected','accepted','accepted_legacy','blocked'])
def test_handoff_cannot_claim_index_or_chat_availability_without_evidence(stage):
    status=handoff_status(stage,{'accepted':True,'validated':True})
    assert status['steps'][3]['state']!='confirmed' and not status['model_use_confirmed']
    if stage=='queued':assert all(s['state']!='confirmed' for s in status['steps'][1:])
    if stage in ('outcome_unknown','sending'):assert status['steps'][2]['state']=='pending'
    if stage=='accepted_legacy':assert status['steps'][2]['state']=='pending'


def test_indexed_remote_and_permitted_local_chat_are_distinct():
    remote=handoff_status('indexed');local=handoff_status('indexed',direction='in',chat_available=True)
    blocked=handoff_status('indexed',direction='in',chat_available=False)
    assert remote['steps'][2]['state']=='confirmed' and remote['steps'][3]['state']=='pending'
    assert local['steps'][3]['state']=='confirmed' and blocked['steps'][3]['state']=='blocked'
    assert 'inbox' in handoff_status('outcome_unknown')['message']
    assert 'fingerprint' in handoff_status('failed',{'error':'TLS certificate mismatch'})['guidance']

# Real signed mutual-TLS handoff with fixture embeddings, then permission change.
from tests.test_v1_7_0a6_channels import pair, route, policy, linked, local_note


def test_live_handoff_status_obeys_receiver_channel_permissions(pair):
    a,b,_,channel=linked(pair);b.start_listener();local_note(a,channel,'A harmless shared garden note.')
    outgoing=a.messages()[0]['handoff_status']
    incoming=b.messages()[0]['handoff_status']
    assert [x['state'] for x in outgoing['steps'][:3]]==['confirmed']*3
    assert outgoing['steps'][3]['state']=='pending'
    assert incoming['steps'][3]['state']=='confirmed'
    policy(b,channel,use_in_chat=False)
    assert b.messages()[0]['handoff_status']['steps'][3]['state']=='blocked'
    assert b.channel_view(channel['id'])['objects'][0]['handoff_status']['steps'][3]['state']=='blocked'
