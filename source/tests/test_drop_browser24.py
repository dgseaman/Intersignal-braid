"""Interactive qualification on a host that allows loopback and Chromium."""
from tests.test_workspace20 import desktop
from tests.test_ui195 import browser


def test_drop_window(browser, desktop):
    service, _, base, _ = desktop
    channel = service.create_channel('Orchard')
    page = browser.new_page()
    page.goto(base)
    page.locator('#openDrop').click()
    page.locator('#targetDrop').select_option(channel['id']+'/')
    assert page.locator('#zoneDrop').is_disabled()
    page.locator('#permitDrop').click()
    page.wait_for_selector('#zoneDrop:enabled')
    with page.expect_popup() as popup:
        page.locator('#floatDrop').click()
    companion = popup.value
    companion.wait_for_selector('#zoneDrop:enabled')
    files = companion.evaluate_handle("""() => {
        const d = new DataTransfer();
        d.items.add(new File(['An idea'], 'orchard.md', {type:'text/markdown'}));
        return d;
    }""")
    companion.dispatch_event('#zoneDrop','drop',{'dataTransfer':files})
    companion.get_by_text('orchard.md', exact=True).wait_for()
    companion.get_by_text('Make capsule',exact=True).click()
    companion.get_by_text('Chat inclusion is off.',exact=False).wait_for()
    assert not service.memory_list(channel['id'])['included_ids']
    companion.locator('#permitDrop').click()
    companion.wait_for_selector('#zoneDrop:disabled')
    companion.close()
    page.close()
