"""Real desktop + Playwright Chromium tests for a loopback-enabled host."""
from tests.test_ui195 import browser, live_ui
from tests.test_workspace20 import desktop
from tests.test_observe import RATING
from braid_client.inference import OpenAICompatibleClient


def open_observe(page, base):
    page.goto(base)
    page.wait_for_function('() => (window.BraidDesktop?.getState())')
    page.click('#startLocalChat')
    page.click('#createChannelButton')
    page.wait_for_selector('#channelChat:not([hidden])')
    page.wait_for_function("() => (document.querySelector('#chatModel').value==='deepseek-v4-flash-0731')")
    page.click('#openObserve')
    page.click('[data-mode="drift"]')
    page.fill('#obP','The prototype works.')


def test_live_stop_and_close(browser, live_ui):
    base,service,finish,requests,_=live_ui
    page=browser.new_page()
    try:
        open_observe(page,base)
        page.click('#obRun')
        page.get_by_text('Running A (1/3)',exact=False).wait_for()
        page.click('#obStop')
        page.get_by_text('Stopped.',exact=False).wait_for()
        assert page.locator('#obRun').is_enabled()
        page.click('#obRun')
        page.get_by_text('Running A (1/3)',exact=False).wait_for()
        page.click('#obClose')
        page.wait_for_selector('#observer',state='hidden')
        assert len(requests)<=2
    finally:
        finish.set()
        page.close()


def test_ui_four_cards_save_reopen_and_handoff(browser,live_ui,monkeypatch):
    import json
    base,service,_,_,_=live_ui
    monkeypatch.setattr(OpenAICompatibleClient,'chat',
        lambda *a,**kw:dict(message=dict(content='<think>test</think>'+RATING)))
    page=browser.new_page()
    try:
        open_observe(page,base)
        page.select_option('#obPreset','authority')
        assert 'expert' in page.input_value('#obB')
        page.check('#obRepeat')
        page.click('#obRun')
        page.get_by_text('4 runs complete · 4 scored').wait_for()
        assert page.locator('.obRunCard').count()==4
        with page.expect_download() as first:
            page.click('#obDownload')
        original=json.loads(first.value.path().read_bytes())
        assert len(original['runs'])==4
        page.click('#obSave')
        page.get_by_text('Saved to Channel memory.',exact=False).wait_for()
        page.click('#obClose')
        page.click('#openObserve')
        page.click('[data-mode="drift"]')
        page.wait_for_selector('#obSaved:visible')
        label=page.locator('#obSaved option').nth(1).text_content()
        assert 'deepseek-v4-flash-0731' in label and 'The prototype works.' in label
        page.select_option('#obSaved',index=1)
        page.get_by_text('Saved receipt ·',exact=False).wait_for()
        assert page.locator('.obRunCard').count()==4
        with page.expect_download() as reopened:
            page.click('#obDownload')
        assert json.loads(reopened.value.path().read_bytes())==original
        page.click('#obFolio')
        page.wait_for_url('**/folio?draft=*')
    finally:
        page.close()


def test_observe_csrf(desktop):
    _,_,_,request=desktop
    for route in ['observe/stream','observe/receipt','observe/folio']:
        assert request('/api/messenger/'+route,{})[0]==403
