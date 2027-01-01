"""Browser -> HTTP -> store checks for optional memory organization and exact review."""
import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest

from tests.test_workspace20 import desktop
from tests.test_ui195 import browser


def test_production_memory_container_ui_runtime():
    node = shutil.which('node')
    if not node:
        pytest.skip('Node is required for shipped container UI runtime checks.')
    result = subprocess.run([node, str(Path(__file__).with_name('memory_ui22_runtime_checks.cjs'))],
                            capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stdout + result.stderr


def test_memory_container_browser_review_assignment_and_portability(desktop, browser, tmp_path):
    service, _, base, _ = desktop
    channel = service.create_channel('Memory collections')
    other = service.create_channel('Destination')
    page = browser.new_page(viewport={'width': 1280, 'height': 1000}, reduced_motion='reduce')
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.goto(base)
    page.wait_for_function('() => (window.BraidDesktop?.getState())')
    page.locator('[data-channel="'+channel['id']+'"]').click()
    page.click('[data-channel-tab="memory"]')
    page.wait_for_function("() => (!document.querySelector('#newMemoryContainer').disabled)")

    def view(ident=channel['id']):
        return service.memory_action('list', {'channel': ident})

    def saved(dialog):
        page.wait_for_function('(id) => !document.getElementById(id).open', arg=dialog)

    # A collection is an organization action, with no implied inclusion.
    page.click('#newMemoryContainer')
    page.fill('#memoryContainerTitle', '<img src=x> Launch')
    page.fill('#memoryContainerDescription', 'Carry decisions together. <script>source</script>')
    page.click('#saveMemoryContainer')
    saved('memoryContainerDialog')
    container = view()['containers'][0]
    assert view()['included_ids'] == []
    assert page.locator('#memoryContainerName').inner_text() == container['title']
    assert page.locator('#memoryContainerSummary img, #memoryContainerSummary script').count() == 0

    for title, marker in [('Launch checklist', 'COPPER-731'), ('Review checklist', 'SILVER-840')]:
        page.click('#newMemoryCapsule')
        assert page.input_value('#memoryContainer') == container['id']
        page.fill('#memoryTitle', title)
        page.fill('#memoryMission', 'Ship useful, bounded software.')
        page.fill('#memoryDecisions', 'Keep the familiar text effect.')
        page.fill('#memoryConstraints', marker+' — review before sharing.')
        page.fill('#memoryNextSteps', 'Test a fresh chat.')
        page.click('#saveMemoryCapsule')
        saved('memoryCapsuleDialog')
    capsules = view()['capsules']
    assert len(capsules) == 2
    assert all(c['container_id'] == container['id'] for c in capsules)
    page.click('#includeShownMemory')
    page.wait_for_function("() => (document.querySelector('#memoryBudget').textContent.startsWith('2 / 4'))")
    selected = view()
    assert len(selected['included_ids']) == 2
    assert f"{selected['context_utf8_bytes']:,} / 12,000 context bytes" in page.locator('#memoryBudget').inner_text()
    assert service.channel(channel['id'])['policy']['use_in_chat'] is False

    # Searching all content does not change the hidden selections.
    page.fill('#memorySearch', 'silver-840')
    assert page.locator('.memory-card').count() == 1
    assert page.locator('#memoryResults').inner_text() == '1 of 2 capsules shown'
    assert len(view()['included_ids']) == 2
    moved = next(c for c in capsules if 'SILVER-840' in c['constraints'])
    page.click('[data-memory-edit="'+moved['id']+'"]')
    page.select_option('#memoryContainer', '')
    page.click('#saveMemoryCapsule')
    saved('memoryCapsuleDialog')
    after = view()
    moved_after = next(c for c in after['capsules'] if c['id'] == moved['id'])
    assert moved_after['container_id'] == '' and moved_after['revision'] == moved['revision'] + 1
    assert moved['id'] not in after['included_ids']
    assert len(after['included_ids']) == 1
    page.fill('#memorySearch', '')
    assert page.locator('.memory-card').count() == 1
    page.select_option('#memoryFilter', 'unfiled')
    assert 'Review checklist' in page.locator('#memoryCapsuleList').inner_text()
    page.select_option('#memoryFilter', container['id'])
    page.click('#editMemoryContainer')
    page.fill('#memoryContainerTitle', 'Launch mission')
    page.click('#saveMemoryContainer')
    saved('memoryContainerDialog')
    assert page.locator('#memoryContainerName').inner_text() == 'Launch mission'

    with page.expect_download() as download_info:
        page.click('#exportMemoryContainer')
    bundle_path = tmp_path / 'launch.braidcontainer'
    download_info.value.save_as(str(bundle_path))
    bundle = json.loads(bundle_path.read_text())
    assert bundle == service.memory_action('container_export', {'id': container['id']})
    assert len(bundle['capsules']) == 1
    page.set_input_files('#memoryContainerFile', str(bundle_path))
    page.wait_for_selector('#memoryImportDialog[open]')
    assert 'COPPER-731' in page.locator('#memoryImportPreview').inner_text()
    assert 'Keep the familiar text effect.' in page.locator('#memoryImportPreview').inner_text()
    assert 'Test a fresh chat.' in page.locator('#memoryImportPreview').inner_text()
    assert 'No container or capsule has been saved' in page.locator('#memoryImportStatus').inner_text()
    assert page.locator('#memoryImportPreview script').count() == 0
    page.get_by_role('button', name='Close memory import', exact=True).click()
    assert len(view()['containers']) == 1 and len(view()['capsules']) == 2

    page.locator('[data-channel="'+other['id']+'"]').click()
    page.click('[data-channel-tab="memory"]')
    page.wait_for_function("() => (!document.querySelector('#newMemoryContainer').disabled)")
    page.set_input_files('#memoryContainerFile', str(bundle_path))
    page.wait_for_selector('#memoryImportDialog[open]')
    page.click('#confirmMemoryImport')
    saved('memoryImportDialog')
    imported = view(other['id'])
    assert len(imported['containers']) == 1 and len(imported['capsules']) == 1
    assert imported['containers'][0]['id'] != container['id']
    assert imported['capsules'][0]['id'] != bundle['capsules'][0]['capsule']['id']
    assert imported['included_ids'] == []
    assert imported['capsules'][0]['constraints'].startswith('COPPER-731')
    assert page.input_value('#memoryFilter') == imported['containers'][0]['id']

    # Cancel, Escape, and X retain unsaved text unless the operator discards it.
    page.click('#newMemoryCapsule')
    page.fill('#memoryTitle', 'Unsaved draft')
    page.once('dialog', lambda dialog: dialog.dismiss())
    page.locator('#memoryCapsuleDialog [data-memory-close]').last.click()
    assert page.locator('#memoryCapsuleDialog').is_visible()
    page.once('dialog', lambda dialog: dialog.dismiss())
    page.keyboard.press('Escape')
    assert page.input_value('#memoryTitle') == 'Unsaved draft'
    page.once('dialog', lambda dialog: dialog.accept())
    page.get_by_role('button', name='Close memory capsule', exact=True).click()
    saved('memoryCapsuleDialog')
    assert len(view(other['id'])['capsules']) == 1
    page.click('#editMemoryContainer')
    page.fill('#memoryContainerDescription', 'Unsaved changes')
    page.once('dialog', lambda dialog: dialog.dismiss())
    page.keyboard.press('Escape')
    assert page.locator('#memoryContainerDialog').is_visible()
    page.once('dialog', lambda dialog: dialog.accept())
    page.get_by_role('button', name='Close memory container', exact=True).click()
    saved('memoryContainerDialog')
    assert view(other['id'])['containers'][0]['description'] != 'Unsaved changes'

    # Responsive collection controls and editors remain within a narrow screen.
    output = os.environ.get('BRAID_UI_ARTIFACTS')
    if output:
        Path(output).mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(Path(output) / 'memory22-desktop.png'))
    for width in (320, 390, 768, 1280):
        page.set_viewport_size({'width': width, 'height': 844})
        assert page.evaluate('() => (document.documentElement.scrollWidth <= innerWidth)'), width
        assert page.locator('#memoryFilter').is_visible()
        page.click('#newMemoryContainer')
        assert page.locator('#memoryContainerTitle').is_visible()
        assert page.evaluate('() => (document.documentElement.scrollWidth <= innerWidth)'), width
        page.get_by_role('button', name='Close memory container', exact=True).click()
    page.set_viewport_size({'width': 390, 'height': 844})
    if output:
        page.screenshot(path=str(Path(output) / 'memory22-mobile.png'))

    page.click('#includeShownMemory')
    page.wait_for_function("() => (document.querySelector('#memoryBudget').textContent.startsWith('1 / 4'))")
    page.click('#clearMemorySelection')
    page.wait_for_function("() => (document.querySelector('#memoryBudget').textContent.startsWith('0 / 4'))")
    assert view(other['id'])['included_ids'] == []
    page.once('dialog', lambda dialog: dialog.accept())
    page.click('#deleteMemoryContainer')
    page.wait_for_function("() => (document.querySelector('#memoryStatus').textContent.includes('kept as Unfiled'))")
    ungrouped = view(other['id'])
    assert ungrouped['containers'] == [] and len(ungrouped['capsules']) == 1
    assert ungrouped['capsules'][0]['container_id'] == '' and ungrouped['included_ids'] == []
    assert service.messages() == [] and errors == []
    page.close()
