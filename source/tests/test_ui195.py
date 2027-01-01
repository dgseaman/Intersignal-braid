"""Live browser -> Braid HTTP -> fixture OpenAI SSE. No physical model claims."""
import json
import re
from playwright.sync_api import expect
import os
from pathlib import Path
import shutil
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from braid_client.messenger import MessengerService
from braid_client.messenger_http import MessengerHTTPServer, MessengerHandler
from folio.integration import FolioSurface


def test_production_markdown_and_stream_runtime():
    node=shutil.which('node')
    if not node:
        pytest.skip('Node.js is needed for the browser-independent UI runtime checks.')
    script=Path(__file__).with_name('ui195_runtime_checks.cjs')
    result=subprocess.run([node,str(script)],text=True,capture_output=True,timeout=15)
    assert result.returncode==0,result.stdout+result.stderr


@pytest.fixture
def live_ui(tmp_path):
    finish = threading.Event()
    requests = []
    answer = ('## Ready\n\nFirst live text.\n\n'
              '```python\nprint("<safe>")\n```\n\n'
              '| Model | Backend |\n| --- | --- |\n| Flash | vLLM |\n\n'
              '**Readable** and `exact code`. <img src=x onerror=alert(1)>\n\n'
              '[Unsafe](javascript:alert(1))\n\n'
              + '\n\n'.join('Paragraph '+str(i)+'. Long answers remain readable.' for i in range(35)))
    class ModelHandler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass
        def do_GET(self):
            assert self.path == '/v1/models'
            raw = json.dumps({'data':[{'id':'deepseek-v4-flash-0731'}]}).encode()
            self.send_response(200)
            self.send_header('Content-Type','application/json')
            self.send_header('Content-Length',str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            requests.append({'path':self.path,'body':body,'authorization':self.headers.get('Authorization')})
            self.send_response(200)
            self.send_header('Content-Type','text/event-stream')
            self.end_headers()
            def send(text, done=False):
                value={'choices':[{'index':0,'delta':{'content':text},'finish_reason':'stop' if done else None}]}
                self.wfile.write(('data: '+json.dumps(value)+'\n\n').encode())
                self.wfile.flush()
            send(answer[:30])
            finish.wait(90)
            send(answer[30:], True)
            self.wfile.write(b'data: [DONE]\n\n')
            self.wfile.flush()
    model = ThreadingHTTPServer(('127.0.0.1',0),ModelHandler)
    mt = threading.Thread(target=model.serve_forever,daemon=True)
    mt.start()
    service=MessengerService(Ed25519PrivateKey.generate(),tmp_path/'inbox',tmp_path/'home')
    service.save_inference_settings({'default_backend':'openai','model':'deepseek-v4-flash-0731',
                                    'openai_base_url':f'http://127.0.0.1:{model.server_port}/v1'})
    server=MessengerHTTPServer(('127.0.0.1',0),MessengerHandler)
    server.messenger=service
    server.folio=FolioSurface(service,server.server_port)
    st=threading.Thread(target=server.serve_forever,daemon=True)
    st.start()
    yield f'http://127.0.0.1:{server.server_port}',service,finish,requests,answer
    finish.set()
    server.shutdown()
    server.server_close()
    model.shutdown()
    model.server_close()
    st.join(3)
    mt.join(3)


@pytest.fixture
def browser():
    sync_api=pytest.importorskip('playwright.sync_api')
    executable=os.environ.get('BRAID_TEST_BROWSER') or shutil.which('chromium')
    chrome=Path('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome')
    if not executable and chrome.exists():
        executable=str(chrome)
    with sync_api.sync_playwright() as pw:
        options={'headless':True}
        if executable:
            options['executable_path']=executable
        try:
            browser=pw.chromium.launch(**options)
        except sync_api.Error as error:
            pytest.skip('Browser unavailable: '+str(error).splitlines()[0])
        yield browser
        browser.close()


def test_first_chat_stream_markdown_settings_and_responsive_ui(live_ui,browser,tmp_path):
    base,service,finish,requests,answer=live_ui
    page=browser.new_page(viewport={'width':1280,'height':900},reduced_motion='reduce')
    errors=[]
    page.on('pageerror',lambda error:errors.append(str(error)))
    page.goto(base)
    page.wait_for_function('() => (window.BraidDesktop?.getState())')
    assert page.locator('#startLocalChat').is_visible()
    assert 'Your AI has a home' in page.locator('#channelList').inner_text()
    page.click('#startLocalChat')
    assert page.locator('#channelDialog').is_visible()
    assert page.locator('#channelName').input_value()=='My AI'
    page.click('#createChannelButton')
    page.wait_for_selector('#channelChat:not([hidden])')
    page.wait_for_function("() => (document.querySelector('#chatModel').value==='deepseek-v4-flash-0731')")
    assert not page.locator('#channelDialog').is_visible()
    assert page.locator('#chatBackend').input_value()=='openai'
    assert not service.channel_list()[0]['policy']['send_to']
    assert not service.channel_list()[0]['policy']['receive_from']
    assert 'No connected rig is needed' in page.locator('.chat-empty').inner_text()
    # Existing servers need no key; optional keys are never echoed back into inputs.
    page.click('#inferenceSettings')
    expect(page.locator('#openaiBaseUrl')).to_have_value(re.compile(r'/v1$'))
    assert page.locator('#openaiApiKey').input_value()==''
    page.fill('#openaiApiKey','ui-fixture-key')
    page.click('#saveInference')
    page.wait_for_function("() => (!document.querySelector('#inferenceDialog').open)")
    page.click('#inferenceSettings')
    assert page.locator('#openaiApiKey').input_value()==''
    page.click('#saveInference')
    page.wait_for_function("() => (!document.querySelector('#inferenceDialog').open)")
    assert service._inference_config()['openai_api_key']=='ui-fixture-key'
    page.click('#inferenceSettings')
    page.check('#clearInferenceKey')
    page.click('#saveInference')
    page.wait_for_function("() => (!document.querySelector('#inferenceDialog').open)")
    assert service._inference_config()['openai_api_key']==''
    page.fill('#chatInput','Show a readable example.')
    page.click('#sendChat')
    page.wait_for_selector('.stream-cursor')
    assert 'First live text' in page.locator('.chat-answer').inner_text()
    assert not finish.is_set(), 'First tokens must render before completion.'
    assert page.locator('.stream-cursor').evaluate("e=>getComputedStyle(e).animationName")=='none'
    assert page.locator('#sendChat').is_disabled()
    output=os.environ.get('BRAID_UI_ARTIFACTS')
    if output:
        Path(output).mkdir(parents=True,exist_ok=True)
        page.screenshot(path=str(Path(output)/'chat195-streaming.png'))
    finish.set()
    page.wait_for_selector('.copy-answer')
    assert requests[0]['body']['stream'] is True
    assert requests[0]['body']['model']=='deepseek-v4-flash-0731'
    assert requests[0]['authorization'] is None
    assert page.locator('.chat-answer h3').inner_text()=='Ready'
    assert page.locator('.chat-answer pre code').inner_text()=='print("<safe>")'
    assert page.locator('.chat-answer table tbody tr').count()==1
    assert page.locator('.chat-answer img').count()==0
    assert page.locator('.chat-answer a[href^="javascript:"]').count()==0
    assert page.locator('.chat-answer').inner_text().endswith('Long answers remain readable.')
    assert page.locator('.stream-cursor').count()==0
    # Reading older paragraphs must not fight the browser's scrolling position.
    page.locator('#chatTurns').evaluate('e=>e.scrollTop=0')
    page.wait_for_selector('#chatLatest:not([hidden])')
    assert page.locator('#chatLatest').is_visible()
    page.click('#chatLatest')
    assert page.locator('#chatTurns').evaluate('e=>e.scrollHeight-e.scrollTop-e.clientHeight')<10
    if output:
        page.screenshot(path=str(Path(output)/'chat195-desktop.png'))
    for width in (320,390,768,1024,1280):
        page.set_viewport_size({'width':width,'height':844})
        assert page.evaluate('() => (document.documentElement.scrollWidth<=innerWidth)'),width
        assert page.locator('#chatInput').is_visible(),width
        assert page.locator('#chatBackend').is_visible(),width
    page.set_viewport_size({'width':390,'height':844})
    if output:
        page.screenshot(path=str(Path(output)/'chat195-mobile.png'))
    assert not errors,errors
    page.close()
