import os
from pathlib import Path
import subprocess
import sys

import pytest

from leanux import bashrc


SCRIPT = r'''
import os, sys
from pathlib import Path
from leanux import bashrc
rc, loader, target, operation, limit = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4], int(sys.argv[5])
store, remove = bashrc._store, bashrc._remove
count = 0
def step(path):
    global count
    if path.name.endswith('.leanux-journal'):
        return
    count += 1
    if count == limit:
        os._exit(73)
def interrupted_store(path, data, expected):
    store(path, data, expected)
    step(path)
def interrupted_remove(path, expected):
    remove(path, expected)
    step(path)
bashrc._store, bashrc._remove = interrupted_store, interrupted_remove
if operation == 'install':
    bashrc.install(rc, loader, target)
elif operation == 'uninstall':
    bashrc.uninstall(rc)
else:
    with bashrc._lock(rc):
        bashrc._recover(rc)
'''


def interrupt(rc, loader, target, operation, step):
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / 'src'), PYTHONDONTWRITEBYTECODE='1')
    result = subprocess.run([sys.executable, '-c', SCRIPT, str(rc), str(loader), str(target), operation, str(step)], env=env, timeout=10)
    assert result.returncode == 73


def snapshot(rc, target):
    files = [rc, bashrc._state_path(rc), target / 'leanux.bash']
    return [p.read_bytes() if p.exists() else None for p in files]


@pytest.mark.parametrize('operation,steps', [('install', 3), ('update', 2), ('uninstall', 3)])
def test_process_crash_at_each_file_operation_recovers(tmp_path, operation, steps):
    for index in range(1, steps + 1):
        case = tmp_path / str(index)
        case.mkdir(mode=0o700)
        rc, loader, target = case / '.bashrc', case / 'loader', case / 'share'
        rc.write_text('export KEEP=yes\n')
        loader.write_text('old loader\n')
        if operation != 'install':
            bashrc.install(rc, loader, target)
        if operation == 'update':
            loader.write_text('new loader\n')
        before = snapshot(rc, target)
        interrupt(rc, loader, target, 'install' if operation == 'update' else operation, index)
        assert bashrc._journal_path(rc).exists()
        with bashrc._lock(rc):
            bashrc._recover(rc)
            bashrc._recover(rc)
        assert snapshot(rc, target) == before
        assert not bashrc._journal_path(rc).exists()


@pytest.mark.parametrize('step', [1, 2, 3])
def test_interrupted_rollback_restarts_without_data_loss(tmp_path, step):
    rc, loader, target = tmp_path / '.bashrc', tmp_path / 'loader', tmp_path / 'share'
    rc.write_text('keep\n')
    loader.write_text('loader\n')
    before = snapshot(rc, target)
    interrupt(rc, loader, target, 'install', 3)
    interrupt(rc, loader, target, 'recover', step)
    with bashrc._lock(rc):
        bashrc._recover(rc)
    assert snapshot(rc, target) == before


def test_recovery_refuses_foreign_modification(tmp_path):
    rc, loader, target = tmp_path / '.bashrc', tmp_path / 'loader', tmp_path / 'share'
    rc.write_text('keep\n')
    loader.write_text('loader\n')
    interrupt(rc, loader, target, 'install', 1)
    (target / 'leanux.bash').write_text('foreign\n')
    with pytest.raises(OSError, match='Wiederherstellungskonflikt'):
        with bashrc._lock(rc):
            bashrc._recover(rc)
    assert (target / 'leanux.bash').read_text() == 'foreign\n'
    assert bashrc._journal_path(rc).exists()


def test_next_operation_recovers_interrupted_install(tmp_path):
    rc, loader, target = tmp_path / '.bashrc', tmp_path / 'loader', tmp_path / 'share'
    rc.write_text('keep\n')
    loader.write_text('loader\n')
    before = snapshot(rc, target)
    interrupt(rc, loader, target, 'install', 2)
    assert bashrc.uninstall(rc) == 'not_installed'
    assert snapshot(rc, target) == before
    assert not bashrc._journal_path(rc).exists()


def test_failed_rollback_remains_recoverable(tmp_path, monkeypatch):
    rc, loader, target = tmp_path / '.bashrc', tmp_path / 'loader', tmp_path / 'share'
    rc.write_text('keep\n')
    loader.write_text('loader\n')
    before = snapshot(rc, target)
    store, remove = bashrc._store, bashrc._remove

    def fail_state(path, data, expected):
        if path.name == '.bashrc.leanux-state':
            raise OSError('original failure')
        return store(path, data, expected)

    def fail_rollback(path, expected):
        raise OSError('rollback failure')

    with monkeypatch.context() as patch:
        patch.setattr(bashrc, '_store', fail_state)
        patch.setattr(bashrc, '_remove', fail_rollback)
        with pytest.raises(OSError, match='original failure') as error:
            bashrc.install(rc, loader, target)
        assert any('rollback failure' in item for item in error.value.__notes__)
    assert bashrc._journal_path(rc).exists()
    assert bashrc.uninstall(rc) == 'not_installed'
    assert snapshot(rc, target) == before


def test_recovery_restores_file_mode_and_xattr(tmp_path):
    rc, loader, target = tmp_path / '.bashrc', tmp_path / 'loader', tmp_path / 'share'
    rc.write_text('keep\n')
    rc.chmod(0o640)
    try:
        os.setxattr(rc, 'user.leanux-test', b'original')
    except OSError:
        pytest.skip('extended attributes unavailable')
    loader.write_text('loader\n')
    interrupt(rc, loader, target, 'install', 3)
    bashrc.uninstall(rc)
    assert rc.stat().st_mode & 0o777 == 0o640
    assert os.getxattr(rc, 'user.leanux-test') == b'original'


def test_replacement_of_parent_directory_does_not_write_to_symlink(tmp_path, monkeypatch):
    rc, loader, target = tmp_path / '.bashrc', tmp_path / 'loader', tmp_path / 'share'
    rc.write_text('keep\n')
    loader.write_text('loader\n')
    target.mkdir(mode=0o700)
    victim = tmp_path / 'victim'
    victim.mkdir(mode=0o700)
    (victim / 'leanux.bash').write_text('foreign\n')
    rename = bashrc._rename_noreplace
    changed = False

    def swap_parent(source, destination):
        nonlocal changed
        if destination.name == 'leanux.bash' and not changed:
            changed = True
            target.rename(tmp_path / 'moved')
            target.symlink_to(victim, target_is_directory=True)
        return rename(source, destination)

    monkeypatch.setattr(bashrc, '_rename_noreplace', swap_parent)
    with pytest.raises(OSError):
        bashrc.install(rc, loader, target)
    assert (victim / 'leanux.bash').read_text() == 'foreign\n'


def test_concurrent_operations_wait_for_same_lock(tmp_path):
    import time
    rc, loader, target = tmp_path / '.bashrc', tmp_path / 'loader', tmp_path / 'share'
    rc.write_text('keep\n')
    loader.write_text('loader\n')
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / 'src'), PYTHONDONTWRITEBYTECODE='1')
    script = 'from pathlib import Path; from leanux import bashrc; import sys; bashrc.install(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]))'
    process = None
    try:
        with bashrc._lock(rc):
            process = subprocess.Popen([sys.executable, '-c', script, str(rc), str(loader), str(target)], env=env)
            time.sleep(0.2)
            assert process.poll() is None
            assert not (target / 'leanux.bash').exists()
        assert process.wait(timeout=10) == 0
        assert (target / 'leanux.bash').read_text() == 'loader\n'
    finally:
        if process is not None and process.poll() is None:
            process.kill()
            process.wait()


@pytest.mark.parametrize('point', ['journal', 'target', 'bashrc'])
def test_crash_immediately_after_atomic_rename(tmp_path, point):
    rc, loader, target = tmp_path / '.bashrc', tmp_path / 'loader', tmp_path / 'share'
    rc.write_text('keep\n')
    loader.write_text('loader\n')
    before = snapshot(rc, target)
    script = r'''
import os, sys
from pathlib import Path
from leanux import bashrc
rc, loader, target, point = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4]
rename, replace = bashrc._rename_noreplace, bashrc.os.replace
def crash_create(source, destination):
    rename(source, destination)
    if (point == 'journal' and destination.name.endswith('.leanux-journal')) or (point == 'target' and destination.name == 'leanux.bash'):
        os._exit(73)
def crash_replace(source, destination):
    replace(source, destination)
    if point == 'bashrc' and Path(destination).name == '.bashrc':
        os._exit(73)
bashrc._rename_noreplace, bashrc.os.replace = crash_create, crash_replace
bashrc.install(rc, loader, target)
'''
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / 'src'), PYTHONDONTWRITEBYTECODE='1')
    result = subprocess.run([sys.executable, '-c', script, str(rc), str(loader), str(target), point], env=env, timeout=10)
    assert result.returncode == 73
    assert bashrc._journal_path(rc).exists()
    bashrc.uninstall(rc)
    assert snapshot(rc, target) == before


def test_committed_transaction_is_not_rolled_back_after_restart(tmp_path):
    rc, loader, target = tmp_path / '.bashrc', tmp_path / 'loader', tmp_path / 'share'
    rc.write_text('keep\n')
    loader.write_text('loader\n')
    script = r'''
import os, sys
from pathlib import Path
from leanux import bashrc
append = bashrc._append_journal
def crash(journal, entry):
    append(journal, entry)
    if entry == 'COMMIT':
        os._exit(73)
bashrc._append_journal = crash
bashrc.install(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]))
'''
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / 'src'), PYTHONDONTWRITEBYTECODE='1')
    result = subprocess.run([sys.executable, '-c', script, str(rc), str(loader), str(target)], env=env, timeout=10)
    assert result.returncode == 73
    with bashrc._lock(rc):
        bashrc._recover(rc)
    assert bashrc.MARKER_BEGIN in rc.read_text()
    assert (target / 'leanux.bash').read_text() == 'loader\n'
    assert bashrc._state_path(rc).exists()
    assert not bashrc._journal_path(rc).exists()


@pytest.mark.parametrize('failed_step', [1, 2, 3])
def test_each_failed_rollback_step_can_be_retried(tmp_path, monkeypatch, failed_step):
    rc, loader, target = tmp_path / '.bashrc', tmp_path / 'loader', tmp_path / 'share'
    rc.write_text('keep\n')
    loader.write_text('loader\n')
    before = snapshot(rc, target)
    interrupt(rc, loader, target, 'install', 3)
    store, remove = bashrc._store, bashrc._remove
    count = 0

    def fail_step(path):
        nonlocal count
        count += 1
        if count == failed_step:
            raise OSError('injected rollback error')

    def checked_store(path, data, expected):
        fail_step(path)
        return store(path, data, expected)

    def checked_remove(path, expected):
        fail_step(path)
        return remove(path, expected)

    with monkeypatch.context() as patch:
        patch.setattr(bashrc, '_store', checked_store)
        patch.setattr(bashrc, '_remove', checked_remove)
        with pytest.raises(OSError, match='injected rollback error'):
            with bashrc._lock(rc):
                bashrc._recover(rc)
    assert bashrc._journal_path(rc).exists()
    with bashrc._lock(rc):
        bashrc._recover(rc)
    assert snapshot(rc, target) == before


def test_rollback_restores_posix_acl_when_supported(tmp_path):
    import shutil
    if not shutil.which('setfacl') or not shutil.which('getfacl'):
        pytest.skip('ACL tools unavailable')
    rc, loader, target = tmp_path / '.bashrc', tmp_path / 'loader', tmp_path / 'share'
    rc.write_text('keep\n')
    loader.write_text('loader\n')
    setup = subprocess.run(['setfacl', '-m', 'u:65534:r--', str(rc)], capture_output=True)
    if setup.returncode:
        pytest.skip('filesystem does not support ACLs')
    before = subprocess.check_output(['getfacl', '-cp', str(rc)])
    interrupt(rc, loader, target, 'install', 3)
    bashrc.uninstall(rc)
    assert subprocess.check_output(['getfacl', '-cp', str(rc)]) == before


def test_journal_directory_sync_failure_is_recoverable(tmp_path, monkeypatch):
    rc, loader, target = tmp_path / '.bashrc', tmp_path / 'loader', tmp_path / 'share'
    rc.write_text('keep\n')
    loader.write_text('loader\n')
    before = snapshot(rc, target)
    with monkeypatch.context() as patch:
        def fail(_path):
            raise OSError('injected sync failure')
        patch.setattr(bashrc, '_sync_dir', fail)
        with pytest.raises(OSError, match='injected sync failure'):
            bashrc.install(rc, loader, target)
    assert bashrc._journal_path(rc).exists()
    bashrc.uninstall(rc)
    assert snapshot(rc, target) == before


def test_journal_symlink_is_rejected_without_touching_target(tmp_path):
    rc, loader, target = tmp_path / '.bashrc', tmp_path / 'loader', tmp_path / 'share'
    victim = tmp_path / 'victim'
    rc.write_text('keep\n')
    loader.write_text('loader\n')
    victim.write_text('foreign\n')
    bashrc._journal_path(rc).symlink_to(victim)
    with pytest.raises(OSError):
        bashrc.install(rc, loader, target)
    assert victim.read_text() == 'foreign\n'
    assert rc.read_text() == 'keep\n'


def test_recovery_does_not_restore_metadata_for_untouched_file(tmp_path):
    rc, loader, target = tmp_path / '.bashrc', tmp_path / 'loader', tmp_path / 'share'
    rc.write_text('keep\n')
    rc.chmod(0o600)
    loader.write_text('loader\n')
    script = r'''
import os, sys
from pathlib import Path
from leanux import bashrc
rename = bashrc._rename_noreplace
def crash(source, target):
    rename(source, target)
    if target.name.endswith('.leanux-journal'):
        os._exit(73)
bashrc._rename_noreplace = crash
bashrc.install(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]))
'''
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / 'src'), PYTHONDONTWRITEBYTECODE='1')
    result = subprocess.run([sys.executable, '-c', script, str(rc), str(loader), str(target)], env=env, timeout=10)
    assert result.returncode == 73
    rc.chmod(0o640)
    with pytest.raises(OSError, match='Wiederherstellungskonflikt'):
        bashrc.uninstall(rc)
    assert rc.stat().st_mode & 0o777 == 0o640
    assert bashrc._journal_path(rc).exists()


def test_interruption_after_rollback_intent_is_recoverable(tmp_path):
    rc, loader, target = tmp_path / '.bashrc', tmp_path / 'loader', tmp_path / 'share'
    rc.write_text('keep\n')
    loader.write_text('loader\n')
    before = snapshot(rc, target)
    interrupt(rc, loader, target, 'install', 3)
    script = r'''
import os, sys
from pathlib import Path
from leanux import bashrc
append = bashrc._append_journal
def crash(journal, entry):
    append(journal, entry)
    if entry.startswith('ROLLBACK:'):
        os._exit(73)
bashrc._append_journal = crash
with bashrc._lock(Path(sys.argv[1])):
    bashrc._recover(Path(sys.argv[1]))
'''
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / 'src'), PYTHONDONTWRITEBYTECODE='1')
    result = subprocess.run([sys.executable, '-c', script, str(rc)], env=env, timeout=10)
    assert result.returncode == 73
    with bashrc._lock(rc):
        bashrc._recover(rc)
    assert snapshot(rc, target) == before


@pytest.mark.parametrize('operation', ['install', 'update', 'uninstall'])
def test_crash_after_each_hooked_filesystem_mutation(tmp_path, operation):
    import hashlib
    import json
    script = r'''
import os, sys
from pathlib import Path
from leanux import bashrc
rc, loader, target, operation, limit = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4], int(sys.argv[5])
count = 0
def hook(function):
    def wrapped(*args, **kwargs):
        global count
        result = function(*args, **kwargs)
        count += 1
        if count == limit:
            os._exit(73)
        return result
    return wrapped
for name in ('fsync', 'unlink', 'replace', 'chmod', 'chown', 'fchmod', 'fchown', 'setxattr', 'utime', 'mkdir'):
    setattr(os, name, hook(getattr(os, name)))
bashrc._rename_noreplace = hook(bashrc._rename_noreplace)
if operation == 'uninstall':
    bashrc.uninstall(rc)
else:
    bashrc.install(rc, loader, target)
'''
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / 'src'), PYTHONDONTWRITEBYTECODE='1')
    for index in range(1, 150):
        case = tmp_path / str(index)
        case.mkdir(mode=0o700)
        rc, loader, target = case / '.bashrc', case / 'loader', case / 'share'
        rc.write_bytes(b'keep\n')
        loader.write_bytes(b'old loader\n')
        if operation != 'install':
            bashrc.install(rc, loader, target)
        if operation == 'update':
            loader.write_bytes(b'new loader\n')
        before = snapshot(rc, target)
        data = loader.read_bytes()
        state = json.dumps({'target': str(target / 'leanux.bash'), 'sha256': hashlib.sha256(data).hexdigest()}).encode()
        if operation == 'uninstall':
            after = [b'keep\n', None, None]
        else:
            after = [(b'keep\n' + bashrc._block(target / 'leanux.bash').encode()), state, data]
        result = subprocess.run([sys.executable, '-c', script, str(rc), str(loader), str(target), operation, str(index)], env=env, timeout=10)
        assert result.returncode in (0, 73), f'{operation}: mutation {index}, exit {result.returncode}'
        with bashrc._lock(rc):
            bashrc._recover(rc)
        assert snapshot(rc, target) in (before, after), f'{operation}: mutation {index}'
        if result.returncode == 0:
            assert index > 5
            break
    else:
        pytest.fail(f'{operation}: boundary sweep did not finish')


def test_rollback_survives_each_hooked_filesystem_mutation(tmp_path):
    script = r'''
import os, sys
from pathlib import Path
from leanux import bashrc
rc, limit = Path(sys.argv[1]), int(sys.argv[2])
count = 0
def hook(function):
    def wrapped(*args, **kwargs):
        global count
        result = function(*args, **kwargs)
        count += 1
        if count == limit:
            os._exit(73)
        return result
    return wrapped
for name in ('fsync', 'unlink', 'replace', 'chmod', 'chown', 'fchmod', 'fchown', 'setxattr', 'utime'):
    setattr(os, name, hook(getattr(os, name)))
bashrc._rename_noreplace = hook(bashrc._rename_noreplace)
with bashrc._lock(rc):
    bashrc._recover(rc)
'''
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / 'src'), PYTHONDONTWRITEBYTECODE='1')
    for index in range(1, 150):
        case = tmp_path / str(index)
        case.mkdir(mode=0o700)
        rc, loader, target = case / '.bashrc', case / 'loader', case / 'share'
        rc.write_bytes(b'keep\n')
        loader.write_bytes(b'loader\n')
        before = snapshot(rc, target)
        interrupt(rc, loader, target, 'install', 3)
        result = subprocess.run([sys.executable, '-c', script, str(rc), str(index)], env=env, timeout=10)
        assert result.returncode in (0, 73), f'rollback mutation {index}, exit {result.returncode}'
        with bashrc._lock(rc):
            bashrc._recover(rc)
        assert snapshot(rc, target) == before, f'rollback mutation {index}'
        if result.returncode == 0:
            assert index > 5
            break
    else:
        pytest.fail('rollback boundary sweep did not finish')


def interrupt_after_commit(rc, loader, target):
    script = r'''
import os, sys
from pathlib import Path
from leanux import bashrc
append = bashrc._append_journal
def crash(journal, entry):
    append(journal, entry)
    if entry == 'COMMIT':
        os._exit(73)
bashrc._append_journal = crash
bashrc.install(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]))
'''
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / 'src'), PYTHONDONTWRITEBYTECODE='1')
    result = subprocess.run([sys.executable, '-c', script, str(rc), str(loader), str(target)], env=env, timeout=10)
    assert result.returncode == 73


@pytest.mark.parametrize('committed', [False, True])
@pytest.mark.parametrize('change', ['mode', 'xattr'])
def test_recovery_rejects_changed_new_metadata_without_touching_any_file(tmp_path, committed, change):
    rc, loader, target = tmp_path / '.bashrc', tmp_path / 'loader', tmp_path / 'share'
    rc.write_text('keep\n')
    loader.write_text('loader\n')
    if committed:
        interrupt_after_commit(rc, loader, target)
    else:
        interrupt(rc, loader, target, 'install', 3)
    victim = target / 'leanux.bash'
    if change == 'mode':
        victim.chmod(0o640)
    else:
        try:
            os.setxattr(victim, 'user.foreign', b'preserve')
        except OSError:
            pytest.skip('extended attributes unavailable')
    journal = bashrc._journal_path(rc)
    before = snapshot(rc, target)
    journal_before = journal.read_bytes()
    mode_before = victim.stat().st_mode
    attrs_before = {key: os.getxattr(victim, key) for key in os.listxattr(victim)}
    with pytest.raises(OSError, match='Wiederherstellungskonflikt'):
        with bashrc._lock(rc):
            bashrc._recover(rc)
    assert snapshot(rc, target) == before
    assert journal.read_bytes() == journal_before
    assert victim.stat().st_mode == mode_before
    assert {key: os.getxattr(victim, key) for key in os.listxattr(victim)} == attrs_before


@pytest.mark.parametrize('corruption', ['missing_entry', 'unknown_entry', 'unknown_marker', 'missing_progress', 'duplicate_key', 'truncated_marker', 'bad_digest', 'missing_metadata', 'unsafe_new_mode', 'invalid_gid'])
def test_commit_rejects_corrupted_or_incomplete_journal(tmp_path, corruption):
    import json
    rc, loader, target = tmp_path / '.bashrc', tmp_path / 'loader', tmp_path / 'share'
    rc.write_text('keep\n')
    loader.write_text('loader\n')
    interrupt_after_commit(rc, loader, target)
    journal = bashrc._journal_path(rc)
    raw = journal.read_bytes()
    line, tail = raw.split(b'\n', 1)
    data = json.loads(line)
    if corruption == 'missing_entry':
        del data['entries']['state']
    elif corruption == 'unknown_entry':
        data['entries']['foreign'] = data['entries']['target']
    elif corruption == 'missing_progress':
        tail = tail.replace(b'\nstate\n', b'\n', 1)
    elif corruption == 'unknown_marker':
        tail = tail.replace(b'\nCOMMIT\n', b'\nSURPRISE\n\nCOMMIT\n')
    elif corruption == 'truncated_marker':
        tail = tail[:-1]
    elif corruption == 'bad_digest':
        data['entries']['target']['new'] = 'Zm9yZWlnbg=='
    elif corruption == 'missing_metadata':
        del data['entries']['target']['new_meta']
    elif corruption == 'unsafe_new_mode':
        data['entries']['target']['new_meta']['mode'] = 0o666
    elif corruption == 'invalid_gid':
        data['entries']['target']['new_meta']['gid'] = 10 ** 80
    if corruption == 'duplicate_key':
        line = line[:-1] + b', "version": 2}'
    else:
        line = json.dumps(data).encode()
    journal.write_bytes(line + b'\n' + tail)
    before, journal_before = snapshot(rc, target), journal.read_bytes()
    with pytest.raises(OSError, match='Ungültiges Wiederherstellungsjournal'):
        with bashrc._lock(rc):
            bashrc._recover(rc)
    assert snapshot(rc, target) == before
    assert journal.read_bytes() == journal_before


def test_untrusted_group_writable_directory_is_rejected(tmp_path):
    unsafe = tmp_path / 'unsafe'
    unsafe.mkdir(mode=0o700)
    unsafe.chmod(0o770)
    rc, loader = unsafe / '.bashrc', tmp_path / 'loader'
    rc.write_text('foreign\n')
    loader.write_text('loader\n')
    with pytest.raises(OSError, match='vertrauenswürdiges Verzeichnis'):
        bashrc.install(rc, loader, tmp_path / 'share')
    assert rc.read_text() == 'foreign\n'
    assert not (tmp_path / 'share').exists()


def test_commit_metadata_conflict_during_transaction_retains_journal(tmp_path, monkeypatch):
    rc, loader, target = tmp_path / '.bashrc', tmp_path / 'loader', tmp_path / 'share'
    rc.write_text('keep\n')
    loader.write_text('loader\n')
    append = bashrc._append_journal

    def modify_after_commit(journal, entry):
        append(journal, entry)
        if entry == 'COMMIT':
            (target / 'leanux.bash').chmod(0o640)

    monkeypatch.setattr(bashrc, '_append_journal', modify_after_commit)
    with pytest.raises(OSError, match='Wiederherstellungskonflikt'):
        bashrc.install(rc, loader, target)
    assert (target / 'leanux.bash').stat().st_mode & 0o777 == 0o640
    assert bashrc._journal_path(rc).exists()


def test_named_acl_with_write_access_is_rejected(tmp_path):
    import shutil
    if not shutil.which('setfacl'):
        pytest.skip('ACL tool unavailable')
    unsafe = tmp_path / 'unsafe'
    unsafe.mkdir(mode=0o700)
    result = subprocess.run(['setfacl', '-m', 'u:65534:rwx', str(unsafe)], capture_output=True)
    if result.returncode:
        pytest.skip('filesystem does not support ACLs')
    rc, loader = unsafe / '.bashrc', tmp_path / 'loader'
    rc.write_text('foreign\n')
    loader.write_text('loader\n')
    with pytest.raises(OSError, match='vertrauenswürdiges Verzeichnis'):
        bashrc.install(rc, loader, tmp_path / 'share')
    assert rc.read_text() == 'foreign\n'


def test_legacy_journal_is_preserved_for_manual_recovery(tmp_path):
    import json
    rc, loader, target = tmp_path / '.bashrc', tmp_path / 'loader', tmp_path / 'share'
    rc.write_text('keep\n')
    loader.write_text('loader\n')
    journal = bashrc._journal_path(rc)
    data = json.dumps({'version': 1, 'target': str(target / 'leanux.bash'), 'entries': {}}).encode()
    journal.write_bytes(data)
    journal.chmod(0o600)
    with pytest.raises(OSError, match='Ungültiges Wiederherstellungsjournal'):
        bashrc.uninstall(rc)
    assert journal.read_bytes() == data
    assert rc.read_text() == 'keep\n'


def test_journal_with_all_progress_removed_does_not_roll_back_committed_files(tmp_path):
    rc, loader, target = tmp_path / '.bashrc', tmp_path / 'loader', tmp_path / 'share'
    rc.write_text('keep\n')
    loader.write_text('loader\n')
    interrupt_after_commit(rc, loader, target)
    journal = bashrc._journal_path(rc)
    journal.write_bytes(journal.read_bytes().split(b'\n', 1)[0])
    before, journal_before = snapshot(rc, target), journal.read_bytes()
    with pytest.raises(OSError, match='Wiederherstellungskonflikt'):
        with bashrc._lock(rc):
            bashrc._recover(rc)
    assert snapshot(rc, target) == before
    assert journal.read_bytes() == journal_before


def test_oversized_old_gid_during_rollback_preserves_journal_and_files(tmp_path):
    import json
    rc, loader, target = tmp_path / '.bashrc', tmp_path / 'loader', tmp_path / 'share'
    rc.write_text('keep\n')
    loader.write_text('loader\n')
    bashrc.install(rc, loader, target)
    interrupt(rc, loader, target, 'uninstall', 1)
    journal = bashrc._journal_path(rc)
    line, separator, tail = journal.read_bytes().partition(b'\n')
    data = json.loads(line)
    data['entries']['target']['old_meta']['gid'] = 10 ** 80
    journal.write_bytes(json.dumps(data).encode() + separator + tail)
    before, journal_before = snapshot(rc, target), journal.read_bytes()
    with pytest.raises(OSError, match='Ungültiges Wiederherstellungsjournal'):
        bashrc.uninstall(rc)
    assert snapshot(rc, target) == before
    assert journal.read_bytes() == journal_before


def test_existing_file_with_writable_named_acl_is_rejected(tmp_path):
    import shutil
    if not shutil.which('setfacl'):
        pytest.skip('ACL tool unavailable')
    target = tmp_path / 'victim'
    target.write_bytes(b'foreign')
    result = subprocess.run(['setfacl', '-m', 'u:65534:rw', str(target)], capture_output=True)
    if result.returncode:
        pytest.skip('filesystem does not support ACLs')
    before_mode = target.stat().st_mode
    before_acl = os.getxattr(target, 'system.posix_acl_access')
    with pytest.raises(OSError, match='Unsichere Datei'):
        bashrc._store(target, b'new', b'foreign')
    assert target.read_bytes() == b'foreign'
    assert target.stat().st_mode == before_mode
    assert os.getxattr(target, 'system.posix_acl_access') == before_acl
