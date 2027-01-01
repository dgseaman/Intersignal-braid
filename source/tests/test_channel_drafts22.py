"""Unsent composer text stays with its Channel in the current browser window."""
from pathlib import Path
import shutil
import subprocess

import pytest

from tests.test_workspace20 import desktop
from tests.test_ui195 import browser, live_ui


def test_delayed_channel_and_conversation_runtime():
    node = shutil.which('node')
    if not node:
        pytest.skip('Node is required for shipped Channel UI race checks.')
    result = subprocess.run([node, str(Path(__file__).with_name('channel_drafts22_runtime_checks.cjs'))],
                            capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stdout + result.stderr


def open_channel(page, channel):
    page.locator('[data-channel="' + channel['id'] + '"]').click()
    page.wait_for_function(
        "name => document.querySelector('#channelTitle').textContent === '#' + name",
        arg=channel['descriptor']['name'],
    )


def test_channel_drafts_survive_navigation_and_archive_but_not_reload(desktop, browser):
    service, _, base, _ = desktop
    first = service.create_channel('First mission')
    second = service.create_channel('Second mission')
    page = browser.new_page()
    page.goto(base)
    page.wait_for_function('() => (window.BraidDesktop?.getState())')
    open_channel(page, first)
    page.fill('#chatInput', 'An unfinished first message.\nKeep its exact text. 🧶')
    open_channel(page, second)
    assert page.locator('#chatInput').input_value() == ''
    page.fill('#chatInput', 'A separate second message.')
    open_channel(page, first)
    first_draft = 'An unfinished first message.\nKeep its exact text. 🧶'
    assert page.locator('#chatInput').input_value() == first_draft
    # Reselecting the current Channel and starting a new conversation retain text.
    open_channel(page, first)
    assert page.locator('#chatInput').input_value() == first_draft
    page.click('#newThread')
    page.wait_for_function("() => (document.querySelector('#threadSelect').value !== '')")
    assert page.locator('#chatInput').input_value() == first_draft
    page.locator('[data-folder="inbox"]').click()
    page.click('#startLocalChat')
    assert page.locator('#chatInput').input_value() == first_draft
    # Archive retains the unsent text while making the composer read-only.
    service.update_channel(first['id'], {'archived': True}, service.channel(first['id'])['revision'])
    page.evaluate('() => (window.BraidDesktop.refresh())')
    assert page.locator('#chatInput').input_value() == first_draft
    assert page.locator('#chatInput').evaluate('e => e.readOnly')
    assert page.locator('#sendChat').is_disabled()
    assert page.locator('#newThread').is_disabled()
    open_channel(page, second)
    assert page.locator('#chatInput').input_value() == 'A separate second message.'
    open_channel(page, first)
    assert page.locator('#chatInput').input_value() == first_draft
    service.update_channel(first['id'], {'archived': False}, service.channel(first['id'])['revision'])
    page.evaluate('() => (window.BraidDesktop.refresh())')
    assert not page.locator('#chatInput').evaluate('e => e.readOnly')
    assert not page.locator('#sendChat').is_disabled()
    assert page.locator('#chatInput').input_value() == first_draft
    # No browser storage is used: reloading starts a fresh window's draft map.
    page.reload()
    page.wait_for_function('() => (window.BraidDesktop?.getState())')
    open_channel(page, first)
    assert page.locator('#chatInput').input_value() == ''
    page.close()


def test_submitted_drafts_do_not_return_and_streaming_keeps_next_message(live_ui, browser):
    base, service, finish, requests, _ = live_ui
    first = service.create_channel('First mission')
    second = service.create_channel('Second mission')
    page = browser.new_page()
    page.goto(base)
    page.wait_for_function('() => (window.BraidDesktop?.getState())')
    open_channel(page, first)
    page.wait_for_function("() => (document.querySelector('#chatModel').value === 'deepseek-v4-flash-0731')")
    page.fill('#chatInput', 'Submit this message once.')
    page.click('#sendChat')
    page.wait_for_selector('.stream-cursor')
    assert page.locator('#chatInput').input_value() == ''
    page.fill('#chatInput', 'The next message, still unsent.')
    # A Channel switch is rejected during the stream without altering the draft.
    open_channel(page, first)
    page.locator('[data-channel="' + second['id'] + '"]').click()
    assert page.locator('#channelTitle').inner_text() == '#First mission'
    assert page.locator('#chatInput').input_value() == 'The next message, still unsent.'
    finish.set()
    page.wait_for_function("() => (!document.querySelector('#sendChat').disabled)")
    open_channel(page, second)
    assert page.locator('#chatInput').input_value() == ''
    open_channel(page, first)
    assert page.locator('#chatInput').input_value() == 'The next message, still unsent.'
    page.click('#sendChat')
    page.wait_for_function("() => (document.querySelectorAll('.copy-answer').length === 2 && !document.querySelector('#sendChat').disabled)")
    open_channel(page, second)
    open_channel(page, first)
    assert page.locator('#chatInput').input_value() == ''
    assert len(requests) == 2
    assert requests[0]['body']['messages'][-1]['content'].find('Submit this message once.') >= 0
    assert requests[1]['body']['messages'][-1]['content'].find('The next message, still unsent.') >= 0
    page.close()
