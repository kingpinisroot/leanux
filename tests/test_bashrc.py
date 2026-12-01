import pytest

from leanux import bashrc


@pytest.fixture
def loader(tmp_path):
    path = tmp_path / "src_leanux" / "leanux.bash"
    path.parent.mkdir()
    path.write_text("# leanux loader stub\n", encoding="utf-8")
    return path


def test_install_copies_loader_and_appends_block(tmp_path, loader):
    bashrc_path = tmp_path / "home" / ".bashrc"
    bashrc_path.parent.mkdir(mode=0o700)
    bashrc_path.write_text("export EDITOR=vi\n", encoding="utf-8")
    target_dir = tmp_path / "share" / "leanux"

    status = bashrc.install(bashrc_path, loader, target_dir)

    assert status == "installed"
    copied = target_dir / "leanux.bash"
    assert copied.is_file()
    assert copied.read_text(encoding="utf-8") == "# leanux loader stub\n"

    content = bashrc_path.read_text(encoding="utf-8")
    assert "export EDITOR=vi" in content
    assert bashrc.MARKER_BEGIN in content
    assert bashrc.MARKER_END in content
    assert str(copied) in content


def test_install_preserves_content_without_trailing_newline(tmp_path, loader):
    bashrc_path = tmp_path / ".bashrc"
    bashrc_path.write_text("alias ll='ls -l'", encoding="utf-8")
    target_dir = tmp_path / "share"

    bashrc.install(bashrc_path, loader, target_dir)

    content = bashrc_path.read_text(encoding="utf-8")
    assert content.startswith("alias ll='ls -l'\n")
    assert bashrc.MARKER_BEGIN in content


def test_install_creates_missing_bashrc(tmp_path, loader):
    bashrc_path = tmp_path / "nested" / ".bashrc"
    target_dir = tmp_path / "share"

    status = bashrc.install(bashrc_path, loader, target_dir)

    assert status == "installed"
    assert bashrc_path.is_file()
    assert bashrc.MARKER_BEGIN in bashrc_path.read_text(encoding="utf-8")


def test_install_is_idempotent(tmp_path, loader):
    bashrc_path = tmp_path / ".bashrc"
    target_dir = tmp_path / "share"

    first = bashrc.install(bashrc_path, loader, target_dir)
    second = bashrc.install(bashrc_path, loader, target_dir)

    assert first == "installed"
    assert second == "already_installed"

    content = bashrc_path.read_text(encoding="utf-8")
    assert content.count(bashrc.MARKER_BEGIN) == 1
    assert content.count(bashrc.MARKER_END) == 1


def test_install_refreshes_loader_copy_on_reinstall(tmp_path, loader):
    bashrc_path = tmp_path / ".bashrc"
    target_dir = tmp_path / "share"
    copied = target_dir / "leanux.bash"

    bashrc.install(bashrc_path, loader, target_dir)
    loader.write_text("# leanux loader v2\n", encoding="utf-8")

    status = bashrc.install(bashrc_path, loader, target_dir)

    assert status == "already_installed"
    assert copied.read_text(encoding="utf-8") == "# leanux loader v2\n"


def test_install_with_missing_loader_fails_without_bashrc_change(tmp_path):
    bashrc_path = tmp_path / ".bashrc"
    bashrc_path.write_text("keep me\n", encoding="utf-8")
    missing = tmp_path / "does_not_exist.bash"

    with pytest.raises(FileNotFoundError):
        bashrc.install(bashrc_path, missing, tmp_path / "share")

    assert bashrc_path.read_text(encoding="utf-8") == "keep me\n"
    assert not (tmp_path / "share" / "leanux.bash").exists()


def test_uninstall_removes_only_marked_block(tmp_path, loader):
    bashrc_path = tmp_path / ".bashrc"
    bashrc_path.write_text(
        "export EDITOR=vi\n"
        "alias ll='ls -l'\n",
        encoding="utf-8",
    )
    target_dir = tmp_path / "share"

    bashrc.install(bashrc_path, loader, target_dir)
    status = bashrc.uninstall(bashrc_path, target_dir)

    assert status == "removed"
    content = bashrc_path.read_text(encoding="utf-8")
    assert "export EDITOR=vi\n" in content
    assert "alias ll='ls -l'\n" in content
    assert bashrc.MARKER_BEGIN not in content
    assert bashrc.MARKER_END not in content
    assert "leanux.bash" not in content
    assert not (target_dir / "leanux.bash").exists()


def test_uninstall_keeps_content_after_block(tmp_path, loader):
    bashrc_path = tmp_path / ".bashrc"
    bashrc_path.write_text("earlier\n", encoding="utf-8")
    target_dir = tmp_path / "share"
    bashrc.install(bashrc_path, loader, target_dir)

    with bashrc_path.open("a", encoding="utf-8") as fh:
        fh.write("later\n")

    status = bashrc.uninstall(bashrc_path, target_dir)

    assert status == "removed"
    content = bashrc_path.read_text(encoding="utf-8")
    assert content == "earlier\nlater\n"


def test_uninstall_without_installation_touches_nothing(tmp_path):
    bashrc_path = tmp_path / ".bashrc"
    bashrc_path.write_text("intact\n", encoding="utf-8")
    target_dir = tmp_path / "share"

    status = bashrc.uninstall(bashrc_path, target_dir)

    assert status == "not_installed"
    assert bashrc_path.read_text(encoding="utf-8") == "intact\n"


def test_uninstall_with_missing_bashrc_reports_not_installed(tmp_path):
    status = bashrc.uninstall(tmp_path / "missing" / ".bashrc", tmp_path / "share")

    assert status == "not_installed"


def test_uninstall_does_not_match_marker_as_substring(tmp_path, loader):
    # Ein Nutzerkommentar, der den Marker nur inline enthält, darf die
    # Deinstallation nicht auslösen.
    bashrc_path = tmp_path / ".bashrc"
    bashrc_path.write_text(
        f"# Anleitung: Block ab {bashrc.MARKER_BEGIN} einfügen\n",
        encoding="utf-8",
    )
    target_dir = tmp_path / "share"
    bashrc.install(bashrc_path, loader, target_dir)

    status = bashrc.uninstall(bashrc_path, target_dir)

    assert status == "removed"
    content = bashrc_path.read_text(encoding="utf-8")
    assert content.startswith("# Anleitung:")


def test_default_bash_home_from_env(monkeypatch):
    monkeypatch.setenv("LEANUX_BASH_HOME", "/tmp/custom-leanux-home")

    assert bashrc.default_bash_home() == __import__("pathlib").Path(
        "/tmp/custom-leanux-home"
    )


def test_default_bashrc_from_env(monkeypatch):
    monkeypatch.setenv("LEANUX_BASHRC", "/tmp/custom-bashrc")

    assert bashrc.default_bashrc() == __import__("pathlib").Path("/tmp/custom-bashrc")


def test_loader_path_points_to_package_file():
    path = bashrc.loader_path()

    assert path.name == "leanux.bash"
    assert path.parent == bashrc.Path(__file__).resolve().parent.parent / "src" / "leanux"


def test_install_quotes_shell_metacharacters_in_loader_path(tmp_path, loader):
    marker = tmp_path / "unexpected-execution"
    target_dir = tmp_path / f"share; touch {marker}; $(touch {marker}) #"
    bashrc_path = tmp_path / ".bashrc"

    bashrc.install(bashrc_path, loader, target_dir)
    content = bashrc_path.read_text(encoding="utf-8")

    assert "shlex" not in content
    assert "'" in content
    import subprocess
    subprocess.run(["bash", "-c", f"source {__import__('shlex').quote(str(bashrc_path))}"], check=True)
    assert not marker.exists()


def test_uninstall_uses_loader_path_recorded_in_block(tmp_path, loader):
    bashrc_path = tmp_path / ".bashrc"
    custom_target = tmp_path / "custom loader directory"
    default_target = tmp_path / "default"

    bashrc.install(bashrc_path, loader, custom_target)
    status = bashrc.uninstall(bashrc_path, default_target)

    assert status == "removed"
    assert not (custom_target / "leanux.bash").exists()
    assert not default_target.exists()


def test_uninstall_rejects_forged_loader_and_preserves_files(tmp_path, loader):
    rc = tmp_path / '.bashrc'
    target = tmp_path / 'share'
    victim = tmp_path / 'other.txt'
    victim.write_text('untouched')
    bashrc.install(rc, loader, target)
    original = rc.read_text()
    rc.write_text(original.replace(str(target / 'leanux.bash'), str(victim)))
    changed = rc.read_text()
    with pytest.raises(OSError):
        bashrc.uninstall(rc)
    assert rc.read_text() == changed
    assert victim.read_text() == 'untouched'
    assert (target / 'leanux.bash').exists()


@pytest.mark.parametrize('extra', [
    '# >>> leanux quickcommand >>>\n',
    '# <<< leanux quickcommand <<<\n',
    'USER_SETTING=keep\n',
])
def test_reject_modified_or_duplicate_markers(tmp_path, loader, extra):
    rc = tmp_path / '.bashrc'
    target = tmp_path / 'share'
    bashrc.install(rc, loader, target)
    rc.write_text(rc.read_text().replace(bashrc.MARKER_END, extra + bashrc.MARKER_END))
    before = rc.read_text()
    with pytest.raises(OSError):
        bashrc.uninstall(rc, target)
    assert rc.read_text() == before
    assert (target / 'leanux.bash').exists()
    with pytest.raises(OSError):
        bashrc.install(rc, loader, target)
    assert rc.read_text() == before


def test_uninstall_rejects_block_without_ownership_record(tmp_path):
    rc = tmp_path / '.bashrc'
    victim = tmp_path / 'leanux.bash'
    victim.write_text('foreign')
    rc.write_text(bashrc._block(victim))
    with pytest.raises(OSError):
        bashrc.uninstall(rc)
    assert victim.read_text() == 'foreign'
    assert rc.read_text() == bashrc._block(victim)


@pytest.mark.parametrize('symlink', [False, True])
def test_install_rejects_foreign_or_symlink_target(tmp_path, loader, symlink):
    rc = tmp_path / '.bashrc'
    target = tmp_path / 'share'
    target.mkdir(mode=0o700)
    victim = tmp_path / 'victim'
    victim.write_text('foreign')
    destination = target / 'leanux.bash'
    if symlink:
        destination.symlink_to(victim)
    else:
        destination.write_text('foreign')
    with pytest.raises(OSError):
        bashrc.install(rc, loader, target)
    assert victim.read_text() == 'foreign'
    assert not rc.exists()
    assert destination.is_symlink() if symlink else destination.read_text() == 'foreign'


def test_uninstall_rejects_changed_loader(tmp_path, loader):
    rc = tmp_path / '.bashrc'
    target = tmp_path / 'share'
    bashrc.install(rc, loader, target)
    before = rc.read_text()
    (target / 'leanux.bash').write_text('foreign replacement')
    with pytest.raises(OSError):
        bashrc.uninstall(rc, target)
    assert rc.read_text() == before
    assert (target / 'leanux.bash').read_text() == 'foreign replacement'


def test_uninstall_rejects_loader_replaced_by_symlink(tmp_path, loader):
    rc = tmp_path / '.bashrc'
    target = tmp_path / 'share'
    bashrc.install(rc, loader, target)
    before = rc.read_text()
    victim = tmp_path / 'victim'
    victim.write_text('foreign')
    destination = target / 'leanux.bash'
    destination.unlink()
    destination.symlink_to(victim)
    with pytest.raises(OSError):
        bashrc.uninstall(rc)
    assert rc.read_text() == before
    assert destination.is_symlink()
    assert victim.read_text() == 'foreign'


def test_install_rejects_incomplete_marker_without_creating_target(tmp_path, loader):
    rc = tmp_path / '.bashrc'
    original = bashrc.MARKER_BEGIN + '\nUSER_SETTING=keep\n'
    rc.write_text(original)
    with pytest.raises(OSError):
        bashrc.install(rc, loader, tmp_path / 'share')
    assert rc.read_text() == original
    assert not (tmp_path / 'share').exists()


@pytest.mark.parametrize('failed_name', ['leanux.bash', '.bashrc.leanux-state', '.bashrc'])
def test_install_write_failure_rolls_back(tmp_path, loader, monkeypatch, failed_name):
    rc = tmp_path / '.bashrc'
    rc.write_text('keep\n')
    target = tmp_path / 'share'
    store = bashrc._store

    def fail(path, data, expected):
        if path.name == failed_name:
            raise OSError('injected failure')
        store(path, data, expected)

    monkeypatch.setattr(bashrc, '_store', fail)
    with pytest.raises(OSError, match='injected'):
        bashrc.install(rc, loader, target)
    assert rc.read_text() == 'keep\n'
    assert not (target / 'leanux.bash').exists()
    assert not (tmp_path / '.bashrc.leanux-state').exists()


def test_update_state_failure_restores_old_loader(tmp_path, loader, monkeypatch):
    rc = tmp_path / '.bashrc'
    target = tmp_path / 'share'
    bashrc.install(rc, loader, target)
    old = (target / 'leanux.bash').read_bytes()
    loader.write_text('updated loader\n')
    store = bashrc._store

    def fail(path, data, expected):
        if path.name == '.bashrc.leanux-state':
            raise OSError('injected failure')
        store(path, data, expected)

    monkeypatch.setattr(bashrc, '_store', fail)
    with pytest.raises(OSError, match='injected'):
        bashrc.install(rc, loader, target)
    assert (target / 'leanux.bash').read_bytes() == old
    bashrc.uninstall(rc)


@pytest.mark.parametrize('failed_name', ['leanux.bash', '.bashrc.leanux-state'])
def test_uninstall_failure_restores_installation(tmp_path, loader, monkeypatch, failed_name):
    rc = tmp_path / '.bashrc'
    target = tmp_path / 'share'
    bashrc.install(rc, loader, target)
    original = rc.read_bytes()
    remove = bashrc._remove

    def fail(path, expected):
        if path.name == failed_name:
            raise OSError('injected failure')
        remove(path, expected)

    monkeypatch.setattr(bashrc, '_remove', fail)
    with pytest.raises(OSError, match='injected'):
        bashrc.uninstall(rc)
    assert rc.read_bytes() == original
    assert (target / 'leanux.bash').read_bytes() == loader.read_bytes()
    assert (tmp_path / '.bashrc.leanux-state').exists()


def test_temp_cleanup_failure_does_not_report_committed_store_as_failure(tmp_path, monkeypatch):
    target = tmp_path / 'target'
    unlink = bashrc.os.unlink

    def fail_temp(path, *args, **kwargs):
        if str(path).split('/')[-1].startswith('.leanux-'):
            raise OSError('cleanup failed')
        return unlink(path, *args, **kwargs)

    monkeypatch.setattr(bashrc.os, 'unlink', fail_temp)
    with pytest.warns(UserWarning, match='cleanup failed'):
        bashrc._store(target, b'data', None)
    assert target.read_bytes() == b'data'


def test_rollback_error_does_not_hide_original(tmp_path, loader, monkeypatch):
    rc = tmp_path / '.bashrc'
    store = bashrc._store

    def fail_state(path, data, expected):
        if path.name == '.bashrc.leanux-state':
            raise OSError('original failure')
        return store(path, data, expected)

    def fail_cleanup(path, expected):
        raise OSError('rollback failure')

    monkeypatch.setattr(bashrc, '_store', fail_state)
    monkeypatch.setattr(bashrc, '_remove', fail_cleanup)
    with pytest.raises(OSError, match='original failure') as error:
        bashrc.install(rc, loader, tmp_path / 'share')
    assert any('rollback failure' in note for note in error.value.__notes__)


def test_replacement_preserves_mode_and_extended_attributes(tmp_path):
    import os
    target = tmp_path / 'target'
    target.write_bytes(b'old')
    target.chmod(0o640)
    try:
        os.setxattr(target, 'user.leanux-test', b'kept')
    except OSError:
        pytest.skip('extended attributes unavailable')
    bashrc._store(target, b'new', b'old')
    assert target.stat().st_mode & 0o777 == 0o640
    assert os.getxattr(target, 'user.leanux-test') == b'kept'


@pytest.mark.parametrize('operation', ['create', 'replace'])
def test_store_failure_before_commit_preserves_existing_data(tmp_path, monkeypatch, operation):
    target = tmp_path / 'target'
    expected = None
    if operation == 'replace':
        target.write_bytes(b'old')
        expected = b'old'

    def fail(*args, **kwargs):
        raise OSError('injected operation failure')

    if operation == 'create':
        monkeypatch.setattr(bashrc, '_rename_noreplace', fail)
    else:
        monkeypatch.setattr(bashrc.os, operation, fail)
    with pytest.raises(OSError, match='injected'):
        bashrc._store(target, b'new', expected)
    if expected is None:
        assert not target.exists()
    else:
        assert target.read_bytes() == expected


def test_store_detects_concurrent_change_before_replace(tmp_path, monkeypatch):
    target = tmp_path / 'target'
    target.write_bytes(b'old')
    copystat = bashrc.shutil.copystat

    def replace_content(*args, **kwargs):
        copystat(*args, **kwargs)
        target.write_bytes(b'foreign')

    monkeypatch.setattr(bashrc.shutil, 'copystat', replace_content)
    with pytest.raises(OSError, match='verändert'):
        bashrc._store(target, b'new', b'old')
    assert target.read_bytes() == b'foreign'


@pytest.mark.xfail(strict=True, reason='Linux has no atomic compare-and-replace against an uncooperative same-UID process')
def test_store_does_not_replace_a_same_uid_file_swapped_after_last_check(tmp_path, monkeypatch):
    victim, foreign = tmp_path / 'victim', tmp_path / 'foreign'
    victim.write_bytes(b'expected')
    foreign.write_bytes(b'foreign')
    replace = bashrc.os.replace

    def swap_then_replace(source, destination, *args, **kwargs):
        if str(destination).endswith('/victim'):
            replace(foreign, victim)
        return replace(source, destination, *args, **kwargs)

    monkeypatch.setattr(bashrc.os, 'replace', swap_then_replace)
    bashrc._store(victim, b'new', b'expected')
    assert victim.read_bytes() == b'foreign'


@pytest.mark.xfail(strict=True, reason='Linux has no atomic compare-and-unlink against an uncooperative same-UID process')
def test_remove_does_not_unlink_a_same_uid_file_swapped_after_last_check(tmp_path, monkeypatch):
    victim, foreign = tmp_path / 'victim', tmp_path / 'foreign'
    victim.write_bytes(b'expected')
    foreign.write_bytes(b'foreign')
    unlink = bashrc.os.unlink

    def swap_then_unlink(path, *args, **kwargs):
        if path == 'victim' and kwargs.get('dir_fd') is not None:
            os.replace(foreign, victim)
        return unlink(path, *args, **kwargs)

    import os
    monkeypatch.setattr(bashrc.os, 'unlink', swap_then_unlink)
    bashrc._remove(victim, b'expected')
    assert victim.read_bytes() == b'foreign'


def test_group_writable_existing_file_is_rejected_without_changes(tmp_path):
    target = tmp_path / 'victim'
    target.write_bytes(b'foreign')
    target.chmod(0o660)
    with pytest.raises(OSError, match='Unsichere Datei'):
        bashrc._store(target, b'new', b'foreign')
    with pytest.raises(OSError, match='Unsichere Datei'):
        bashrc._remove(target, b'foreign')
    assert target.read_bytes() == b'foreign'
    assert target.stat().st_mode & 0o777 == 0o660
