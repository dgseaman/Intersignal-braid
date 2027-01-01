"""Public source packaging excludes private review documents and live profiles."""
import importlib.util
from pathlib import Path
import zipfile

SPEC=importlib.util.spec_from_file_location('public_package20',Path(__file__).parents[1]/'packaging/package_preview.py')
package=importlib.util.module_from_spec(SPEC);SPEC.loader.exec_module(package)


def test_public_source_has_runtime_tests_and_public_instructions(tmp_path):
    target=tmp_path/'source.zip';package.source_archive(target)
    with zipfile.ZipFile(target) as archive:
        names=archive.namelist()
        for name in ('braid_client/native_entry.py','braid_client/mcp_server.py','folio/integration.py','tests/test_chef_backend20.py','release/start_preview.py','packaging/build_desktop.py','README_2_2.md','docs/2.2/MEMORY_CONTAINERS.md','MEMORY_CONTAINERS.md'):
            assert 'Braid-2.6-source/'+name in names
        assert 'Observe the observer.' in archive.read('Braid-2.6-source/README.md').decode()
        assert not any('/docs/2.0/' in n or 'DRAFT_' in n or 'DEMO_SPENDING' in n or '/.git/' in n for n in names)
        assert not any(n.endswith(('.key','.pem','.sqlite3','.db')) for n in names)
        private_markers=(b'/Users/'+b'council', b'Nassau'+b' Street')
        assert not any(marker in archive.read(n) for n in names for marker in private_markers)


def test_public_sources_ignore_runtime_credentials_and_unknown_folders(tmp_path):
    for name in ('braid_client/code.py','braid_client/secret.key','braid_client/profile.sqlite3','docs/2.0/DRAFT_PRESS_RELEASE.md','docs/2.1/DRAFT_PRESS_RELEASE.md','docs/2.1/private.txt','work/private.py','DEMO_SPENDING_2026-09-07.md'):
        path=tmp_path/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_text('fixture')
    assert [str(relative) for _,relative in package.public_sources(tmp_path)]==['braid_client/code.py']
