"""Capsule UI boundaries and the shipped browser workflow."""
from pathlib import Path
import json
import os
import shutil
import subprocess

import pytest

from tests.test_workspace20 import desktop
from tests.test_ui195 import browser


def test_production_memory_capsule_ui_runtime():
    node = shutil.which('node')
    if not node:
        pytest.skip('Node is required for shipped capsule UI runtime checks.')
    result = subprocess.run(
        [node, str(Path(__file__).with_name('memory_ui21_runtime_checks.cjs'))],
        capture_output=True, text=True, timeout=20,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_memory_capsule_browser_local_lifecycle_and_portability(desktop, browser, tmp_path):
    """Real browser -> HTTP -> persisted capsule store, with explicit file review."""
    service, _, base, _ = desktop
    c = service.create_channel('Launch mission')
    other = service.create_channel('Other mission')
    page = browser.new_page(viewport={'width': 1280, 'height': 900}, reduced_motion='reduce')
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.goto(base)
    page.wait_for_function('() => (window.BraidDesktop?.getState())')
    page.locator('[data-channel="'+c['id']+'"]').click()
    page.click('[data-channel-tab="memory"]')
    page.wait_for_function("() => (!document.querySelector('#newMemoryCapsule').disabled)")
    assert 'Channel context is off' in page.locator('#memoryScope').inner_text()
    assert 'Nothing is captured automatically' in page.locator('#memoryCapsuleList').inner_text()
    page.click('#newMemoryCapsule')
    page.fill('#memoryTitle', '<img src=x onerror=alert(1)> Mission')
    page.fill('#memoryMission', 'Ship useful software. <script>untrusted()</script>')
    page.fill('#memoryDecisions', 'Keep the current text effect.\nUse Channels inclusion.')
    page.fill('#memoryConstraints', 'No automatic sharing.')
    page.fill('#memoryNextSteps', 'Test on Mac and Windows.')
    page.click('#saveMemoryCapsule')
    page.wait_for_function("() => (!document.querySelector('#memoryCapsuleDialog').open)")
    page.wait_for_selector('.memory-card')
    first = service.memory_action('list', {'channel': c['id']})
    assert len(first['capsules']) == 1 and first['included_ids'] == []
    ident = first['capsules'][0]['id']
    assert page.locator('.memory-card h3').inner_text().startswith('<img')
    assert page.locator('#memoryCapsuleList img, #memoryCapsuleList script').count() == 0
    # Selecting the capsule is separate from granting the Channel chat access.
    page.locator('[data-memory-include="'+ident+'"]').check()
    page.wait_for_function("() => (document.querySelector('#memoryStatus').textContent.includes('inclusion saved'))")
    assert service.memory_action('list', {'channel': c['id']})['included_ids'] == [ident]
    assert service.channel(c['id'])['policy']['use_in_chat'] is False
    page.click('#channelSettings')
    page.check('#channelUse')
    page.click('#saveChannelPolicy')
    page.wait_for_function("() => (!document.querySelector('#channelDialog').open)")
    assert 'Selected capsules may be supplied' in page.locator('#memoryScope').inner_text()
    # Editing requires re-review and drops the stored inclusion until chosen again.
    page.click('[data-memory-edit="'+ident+'"]')
    assert 'turns inclusion off' in page.locator('#memoryEditorStatus').inner_text()
    page.fill('#memoryTitle', 'Launch mission')
    page.fill('#memoryMission', 'Keep the product useful and bounded.')
    page.click('#saveMemoryCapsule')
    page.wait_for_function("() => (!document.querySelector('#memoryCapsuleDialog').open)")
    assert service.memory_action('list', {'channel': c['id']})['included_ids'] == []
    assert not page.locator('[data-memory-include="'+ident+'"]').is_checked()
    # The file contains the same bounded reviewed capsule, never a whole conversation.
    with page.expect_download() as download_info:
        page.click('[data-memory-export="'+ident+'"]')
    exported_path = tmp_path / 'launch.braidmemory'
    download_info.value.save_as(str(exported_path))
    exported = json.loads(exported_path.read_text())
    assert exported == service.memory_action('export', {'id': ident})
    page.set_input_files('#memoryCapsuleFile', str(exported_path))
    page.wait_for_selector('#memoryImportDialog[open]')
    assert 'No capsule has been saved' in page.locator('#memoryImportStatus').inner_text()
    assert len(service.memory_action('list', {'channel': c['id']})['capsules']) == 1
    page.get_by_role('button', name='Close memory import', exact=True).click()
    assert len(service.memory_action('list', {'channel': c['id']})['capsules']) == 1
    # Portability across Channels is explicit, and imported copies start excluded.
    page.locator('[data-channel="'+other['id']+'"]').click()
    page.click('[data-channel-tab="memory"]')
    page.wait_for_function("() => (!document.querySelector('#newMemoryCapsule').disabled)")
    assert page.locator('.memory-card').count() == 0
    page.set_input_files('#memoryCapsuleFile', str(exported_path))
    page.wait_for_selector('#memoryImportDialog[open]')
    assert 'Keep the product useful and bounded' in page.locator('#memoryImportPreview').inner_text()
    page.click('#confirmMemoryImport')
    page.wait_for_function("() => (!document.querySelector('#memoryImportDialog').open)")
    imported = service.memory_action('list', {'channel': other['id']})
    assert len(imported['capsules']) == 1 and imported['included_ids'] == []
    assert imported['capsules'][0]['id'] != ident
    assert imported['capsules'][0]['provenance']['kind'] == 'imported_file'
    assert service.messages() == []
    output = os.environ.get('BRAID_UI_ARTIFACTS')
    if output:
        Path(output).mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(Path(output) / 'memory21-desktop.png'))
    for width in (320, 390, 768, 1280):
        page.set_viewport_size({'width': width, 'height': 844})
        assert page.evaluate('() => (document.documentElement.scrollWidth <= innerWidth)'), width
        page.click('#newMemoryCapsule')
        assert page.locator('#memoryTitle').is_visible()
        assert page.evaluate('() => (document.documentElement.scrollWidth <= innerWidth)'), width
        page.get_by_role('button', name='Close memory capsule', exact=True).click()
    page.set_viewport_size({'width': 390, 'height': 844})
    if output:
        page.screenshot(path=str(Path(output) / 'memory21-mobile.png'))
    assert errors == []
    page.close()
