"""Pure bootstrap checks: integrity, isolation, cached launch and no live installs."""
import hashlib
import json
from pathlib import Path
from unittest.mock import Mock
import zipfile

import pytest

from release import start_preview as boot


@pytest.fixture
def bundle(tmp_path,monkeypatch):
    root=tmp_path/'download';root.mkdir()
    wheel=root/('braid_client-'+boot.VERSION+'-py3-none-any.whl')
    with zipfile.ZipFile(wheel,'w') as archive:
        archive.writestr('braid_client-'+boot.VERSION+'.dist-info/METADATA','Name: braid-client\nVersion: '+boot.VERSION+'\n')
    (root/'dependencies.txt').write_text('numpy==2.3.5; python_version >= "3.11"\ncryptography==46.0.4\n')
    (root/'bundle-manifest.json').write_text(json.dumps({'version':boot.VERSION,'wheel':wheel.name,'sha256':hashlib.sha256(wheel.read_bytes()).hexdigest()}))
    monkeypatch.setattr(boot,'ROOT',root)
    monkeypatch.setattr(boot,'cache_home',lambda:tmp_path/'cache')
    return root,boot.verify_bundle(root)


def test_default_profile_matches_native_preview_and_is_not_stable():
    from braid_client.native_entry import default_preview_profile
    assert boot.default_profile()==default_preview_profile()
    assert boot.default_profile().name in ('Braid 2.6 Preview','braid-2.6-preview')


def test_check_verifies_without_creating_runtime_or_profile(bundle,tmp_path,monkeypatch,capsys):
    root,(_,_,identity)=bundle
    monkeypatch.setattr(boot.subprocess,'Popen',Mock(side_effect=AssertionError('Check must not start a process')))
    profile=tmp_path/'app-profile'
    assert boot.main(['--check','--profile',str(profile)])==0
    assert json.loads(capsys.readouterr().out)=={'verified':True,**identity}
    assert not profile.exists() and not boot.cache_home().exists()


def test_changed_wheel_fails_before_cache_or_profile_creation(bundle,tmp_path):
    root,(wheel,_,_)=bundle
    wheel.write_bytes(wheel.read_bytes()+b'tampered')
    assert boot.main(['--profile',str(tmp_path/'profile')])==2
    assert not boot.cache_home().exists() and not (tmp_path/'profile').exists()


@pytest.mark.parametrize('field,value',[('version','1.9.5'),('wheel','../outside.whl')])
def test_manifest_identity_must_match_exact_release(bundle,field,value):
    root,_=bundle
    path=root/'bundle-manifest.json';manifest=json.loads(path.read_text());manifest[field]=value;path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError,match='identity'):boot.verify_bundle(root)


def test_metadata_version_must_match_even_when_hash_matches(bundle):
    root,(wheel,_,_)=bundle
    with zipfile.ZipFile(wheel,'w') as archive:archive.writestr('wrong.dist-info/METADATA','Name: braid-client\nVersion: 1.9.5\n')
    path=root/'bundle-manifest.json';manifest=json.loads(path.read_text());manifest['sha256']=hashlib.sha256(wheel.read_bytes()).hexdigest();path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError,match='metadata'):boot.verify_bundle(root)


@pytest.mark.parametrize('line',['numpy>=1','--index-url https://example.invalid','thing @ https://example.invalid/thing.whl','-r another.txt'])
def test_unpinned_or_redirecting_requirements_are_refused(bundle,line):
    root,(_,requirements,_)=bundle;requirements.write_text(line+'\n')
    with pytest.raises(ValueError,match='pinned'):boot.verify_bundle(root)


@pytest.mark.parametrize('flag',['--offline','--stop'])
def test_missing_runtime_never_installs_for_offline_or_stop(bundle,tmp_path,monkeypatch,flag):
    monkeypatch.setattr(boot.subprocess,'run',Mock(side_effect=AssertionError('No install allowed')))
    monkeypatch.setattr(boot.venv,'EnvBuilder',Mock(side_effect=AssertionError('No runtime should be created')))
    assert boot.main([flag,'--profile',str(tmp_path/'profile')])==2
    assert not boot.cache_home().exists() and not (tmp_path/'profile').exists()


def test_first_install_is_isolated_pinned_and_cached_outside_profile(bundle,tmp_path,monkeypatch):
    _,(wheel,requirements,identity)=bundle
    def create(path):
        python=path/('Scripts/python.exe' if boot.os.name=='nt' else 'bin/python')
        python.parent.mkdir(parents=True);python.write_bytes(b'fixture, never executed')
    builder=Mock();builder.create.side_effect=create
    factory=Mock(return_value=builder);runner=Mock()
    monkeypatch.setattr(boot.venv,'EnvBuilder',factory);monkeypatch.setattr(boot.subprocess,'run',runner)
    profile=tmp_path/'app-profile'
    python=boot.prepare_runtime(wheel,requirements,identity,profile)
    assert not profile.exists() and boot.cache_home() in python.parents
    assert factory.call_args.kwargs=={'with_pip':True,'clear':False,'system_site_packages':False}
    commands=[call.args[0] for call in runner.call_args_list]
    assert len(commands)==3 and all(command[:2]==[str(python),'-I'] for command in commands)
    assert '--isolated' in commands[0] and commands[0][-2:]==['-r',str(requirements)]
    assert '--no-index' in commands[1] and '--no-deps' in commands[1] and commands[1][-1]==str(wheel)
    assert json.loads((python.parents[1]/'preview-runtime.json').read_text())==identity
    assert boot.prepare_runtime(wheel,requirements,identity,profile,offline=True)==python
    assert runner.call_count==3 and factory.call_count==1


def test_runtime_identity_mismatch_never_reinstalls_in_place(bundle,tmp_path,monkeypatch):
    _,(wheel,requirements,identity)=bundle
    runtime=boot.runtime_location(identity);runtime.mkdir(parents=True)
    (runtime/'preview-runtime.json').write_text(json.dumps({**identity,'wheel_sha256':'0'*64}))
    monkeypatch.setattr(boot.venv,'EnvBuilder',Mock(side_effect=AssertionError('No replacement permitted')))
    with pytest.raises(ValueError,match='identity'):boot.prepare_runtime(wheel,requirements,identity,tmp_path/'profile')


def test_profile_and_runtime_cannot_overlap(bundle):
    _,(wheel,requirements,identity)=bundle
    runtime=boot.runtime_location(identity)
    with pytest.raises(ValueError,match='separate'):boot.prepare_runtime(wheel,requirements,identity,runtime)
    assert not runtime.exists() and not runtime.parent.exists()


def test_runtime_lock_serializes_preparation(bundle):
    root,_=bundle
    with boot.install_lock(root/'runtime.lock'):
        with pytest.raises(ValueError,match='already being prepared'):
            with boot.install_lock(root/'runtime.lock'):pass


def test_foreground_launch_uses_isolated_installed_native_entry(bundle,tmp_path,monkeypatch):
    python=tmp_path/'cache/python';child=Mock();child.wait.return_value=0
    monkeypatch.setattr(boot,'prepare_runtime',Mock(return_value=python))
    popen=Mock(return_value=child);monkeypatch.setattr(boot.subprocess,'Popen',popen)
    profile=tmp_path/'profile'
    assert boot.main(['--profile',str(profile),'--port','8765','--no-browser'])==0
    assert popen.call_args.args[0]==[str(python),'-I','-c',boot.ENTRY,'--profile',str(profile),'--port','8765','--no-browser']
    assert not profile.exists()


def test_ctrl_c_requests_native_stop_before_termination(bundle,tmp_path,monkeypatch):
    python=tmp_path/'cache/python';child=Mock();child.wait.side_effect=[KeyboardInterrupt,0]
    monkeypatch.setattr(boot,'prepare_runtime',Mock(return_value=python))
    monkeypatch.setattr(boot.subprocess,'Popen',Mock(return_value=child))
    stop=Mock();monkeypatch.setattr(boot.subprocess,'run',stop)
    profile=tmp_path/'profile'
    assert boot.main(['--profile',str(profile)])==0
    assert stop.call_args.args[0]==[str(python),'-I','-c',boot.ENTRY,'--profile',str(profile),'--stop']
    child.terminate.assert_not_called()
