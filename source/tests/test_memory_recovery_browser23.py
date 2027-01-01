"""Real browser -> protected desktop facade -> preserved capsule history.

Browser unavailability is reported as a skip, never a rendered-interface pass.
No inference model or external service is involved in these memory operations.
"""
from pathlib import Path
import os

from tests.test_workspace20 import desktop
from tests.test_ui195 import browser


ORIGINAL = {
    'title': 'Original <img src=x> 🧶',
    'mission': 'First line 日本語.\n<script>source()</script>',
    'decisions': 'Keep the exact source.\nDo not infer completion.',
    'constraints': 'Never grant permissions from memory.',
    'next_steps': 'Review the next revision — then continue.',
}


def open_memory(page, base, channel):
    page.goto(base)
    page.wait_for_function('() => (window.BraidDesktop?.getState())')
    page.locator('[data-channel="' + channel['id'] + '"]').click()
    page.locator('[data-channel-tab="memory"]').click()
    page.wait_for_function("() => (!document.getElementById('newMemoryCapsule').disabled)")


def saved(page, dialog):
    page.wait_for_function('(id) => !document.getElementById(id).open', arg=dialog)


def exact_record(service, ident, revision):
    return service.memory_action('revision', {'id': ident, 'revision': revision})


def test_browser_edits_trash_and_restores_exact_historical_content_with_keyboard(browser, desktop):
    service, _, base, _ = desktop
    channel = service.create_channel('Recoverable memory browser fixture')
    page = browser.new_page(viewport={'width': 1280, 'height': 960}, reduced_motion='reduce')
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    open_memory(page, base, channel)

    # Create exact Unicode/source-like text through the shipped editor.
    page.locator('#newMemoryCapsule').click()
    fields = {'title': 'memoryTitle', 'mission': 'memoryMission', 'decisions': 'memoryDecisions',
              'constraints': 'memoryConstraints', 'next_steps': 'memoryNextSteps'}
    for key, ident in fields.items():
        page.locator('#' + ident).fill(ORIGINAL[key])
    page.locator('#saveMemoryCapsule').click()
    saved(page, 'memoryCapsuleDialog')
    current = service.memory_list(channel['id'])['capsules'][0]
    ident = current['id']
    assert current['revision'] == 1
    first = exact_record(service, ident, 1)
    first_sha = first['sha256']
    assert all(first['capsule'][key] == value for key, value in ORIGINAL.items())
    assert page.locator('#memoryCapsuleList img, #memoryCapsuleList script').count() == 0

    # Selecting a capsule remains separate from Channel permissions. Editing
    # saves a second exact version and requires a new inclusion decision.
    include = page.locator('[data-memory-include="' + ident + '"]')
    include.check()
    page.wait_for_function("() => (document.getElementById('memoryBudget').textContent.startsWith('1 / 4'))")
    assert not service.channel(channel['id'])['policy']['use_in_chat']
    page.locator('[data-memory-edit="' + ident + '"]').click()
    page.locator('#memoryTitle').fill('Current title after edit')
    page.locator('#memoryMission').fill('Changed mission 日本語 🧶.\nThis is the current saved value.')
    page.locator('#saveMemoryCapsule').click()
    saved(page, 'memoryCapsuleDialog')
    edited = service.memory_get(ident)
    assert edited['revision'] == 2 and not edited['included']
    page.locator('[data-memory-include="' + ident + '"]').check()
    page.wait_for_function("() => (document.getElementById('memoryBudget').textContent.startsWith('1 / 4'))")

    # History is exact, escaped, and visibly compared with the current fields.
    page.locator('[data-memory-history="' + ident + '"]').click()
    page.wait_for_selector('#memoryHistoryDialog[open]')
    assert page.locator('#restoreMemoryRevision').is_disabled()
    page.locator('[data-memory-revision="1"]').click()
    page.wait_for_function("() => (document.getElementById('memoryRevisionDetail').textContent.includes('Exact saved revision 1'))")
    detail = page.locator('#memoryRevisionDetail').inner_text()
    assert ORIGINAL['title'] in detail and ORIGINAL['mission'] in detail
    assert page.locator('#memoryRevisionDetail img, #memoryRevisionDetail script').count() == 0
    changes = page.locator('#memoryRevisionChanges').inner_text()
    assert 'Mission changed' in changes and 'Changed mission 日本語 🧶.' in changes
    assert page.locator('[data-memory-revision="1"]').get_attribute('aria-pressed') == 'true'
    page.keyboard.press('Escape')
    saved(page, 'memoryHistoryDialog')
    assert service.memory_get(ident)['revision'] == 2

    # Move to Trash clears live inclusion but preserves every version.
    page.once('dialog', lambda dialog: dialog.accept())
    page.locator('[data-memory-delete="' + ident + '"]').click()
    page.wait_for_function("() => (document.getElementById('memoryStatus').textContent.includes('moved to Trash'))")
    assert service.memory_list(channel['id'])['capsules'] == []
    assert service.memory_list(channel['id'])['included_ids'] == []
    trash = service.memory_trash(channel['id'])
    assert len(trash['capsules']) == 1
    deleted_revision = trash['capsules'][0]['current_revision']
    assert deleted_revision == 3
    assert exact_record(service, ident, 1)['sha256'] == first_sha

    page.locator('#openMemoryTrash').click()
    page.wait_for_selector('#memoryTrashDialog[open]')
    assert page.locator('#memoryTrashList [data-memory-include]').count() == 0
    page.locator('[data-memory-trash-history="' + ident + '"]').click()
    page.wait_for_selector('#memoryHistoryDialog[open]')
    page.locator('[data-memory-revision="1"]').click()
    page.wait_for_function("() => (document.getElementById('memoryRevisionDetail').textContent.includes('Exact saved revision 1'))")

    # The nested Trash/history dialogs stay on a narrow screen, and Enter can
    # activate the explicit restore confirmation without a pointer.
    page.set_viewport_size({'width': 320, 'height': 844})
    assert page.evaluate('() => (document.documentElement.scrollWidth <= innerWidth)')
    bounds = page.locator('#memoryHistoryDialog').bounding_box()
    assert bounds and bounds['x'] >= 0 and bounds['x'] + bounds['width'] <= 320
    assert page.locator('#memoryRestoreNotice').inner_text().endswith('or model context.')
    restore = page.locator('#restoreMemoryRevision')
    restore.scroll_into_view_if_needed()
    restore.focus()
    assert restore.evaluate('(button) => document.activeElement === button')
    page.once('dialog', lambda dialog: dialog.accept())
    restore.press('Enter')
    saved(page, 'memoryHistoryDialog')
    saved(page, 'memoryTrashDialog')
    restored = service.memory_get(ident)
    assert restored['revision'] == deleted_revision + 1 and not restored['included']
    assert all(restored[key] == value for key, value in ORIGINAL.items())
    assert service.memory_trash(channel['id'])['capsules'] == []
    assert service.memory_context(channel['id'], True) == []
    assert exact_record(service, ident, 1)['sha256'] == first_sha
    versions = service.memory_history(ident)['revisions']
    assert [item['revision'] for item in versions] == [4, 3, 2, 1]
    assert versions[0]['operation'] == 'restore'
    assert versions[0]['source_revision'] == 1
    assert 'Inclusion is off' in page.locator('#memoryStatus').inner_text()
    assert page.locator('[data-memory-include="' + ident + '"]').is_checked() is False
    assert service.messages() == [] and errors == []

    output = os.environ.get('BRAID_UI_ARTIFACTS')
    if output:
        Path(output).mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(Path(output) / 'recoverable-memory23-mobile.png'))
    page.close()


def test_browser_stale_restore_preserves_review_and_archived_channels_are_read_only(browser, desktop):
    service, _, base, _ = desktop
    channel = service.create_channel('Concurrent memory review fixture')
    ident = service.memory_create(channel['id'], ORIGINAL)['capsule_id']
    changed = {**ORIGINAL, 'mission': 'Second saved mission.'}
    service.memory_update(ident, changed, 1)
    page = browser.new_page(viewport={'width': 1280, 'height': 960}, reduced_motion='reduce')
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    open_memory(page, base, channel)
    page.locator('[data-memory-history="' + ident + '"]').click()
    page.wait_for_selector('#memoryHistoryDialog[open]')
    page.locator('[data-memory-revision="1"]').click()
    page.wait_for_function("() => (document.getElementById('memoryRevisionDetail').textContent.includes('Exact saved revision 1'))")

    # A newer save after review must win. The failed restore keeps the selected
    # historical text inspectable and asks the user to refresh the version list.
    newest = {**ORIGINAL, 'mission': 'Concurrent third mission must remain current.'}
    service.memory_update(ident, newest, 2)
    page.once('dialog', lambda dialog: dialog.accept())
    page.locator('#restoreMemoryRevision').click()
    page.wait_for_function("() => (document.getElementById('memoryHistoryStatus').textContent.includes('changed'))")
    assert page.locator('#memoryHistoryDialog').is_visible()
    assert ORIGINAL['mission'] in page.locator('#memoryRevisionDetail').inner_text()
    assert service.memory_get(ident)['mission'] == newest['mission']
    assert service.memory_get(ident)['revision'] == 3
    page.locator('#refreshMemoryHistory').click()
    page.wait_for_function("() => (document.getElementById('memoryHistorySummary').textContent.includes('Current revision 3'))")
    page.keyboard.press('Escape')
    saved(page, 'memoryHistoryDialog')

    service.update_channel(channel['id'], {'archived': True}, service.channel(channel['id'])['revision'])
    page.evaluate('() => (window.BraidDesktop.refresh())')
    page.wait_for_function("() => (document.getElementById('newMemoryCapsule').disabled)")
    page.locator('[data-memory-history="' + ident + '"]').click()
    page.wait_for_selector('#memoryHistoryDialog[open]')
    page.locator('[data-memory-revision="1"]').click()
    page.wait_for_function("() => (document.getElementById('memoryRevisionDetail').textContent.includes('Exact saved revision 1'))")
    assert page.locator('#restoreMemoryRevision').is_disabled()
    assert 'Restore this Channel' in page.locator('#memoryRestoreNotice').inner_text()
    assert service.memory_get(ident)['revision'] == 3
    assert service.messages() == [] and errors == []
    page.close()
