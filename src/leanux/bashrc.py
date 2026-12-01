"""Install and remove the managed Bash integration."""

import hashlib
import base64
import ctypes
import errno
import fcntl
import json
import os
import shlex
import shutil
import stat
import tempfile
import warnings
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

MARKER_BEGIN = "# >>> leanux quickcommand >>>"
MARKER_END = "# <<< leanux quickcommand <<<"
_EXPECTED_STATES: ContextVar[tuple[dict | None, dict | None] | None] = ContextVar("leanux_expected_states", default=None)

BLOCK_TEMPLATE = (
    "{begin}\n"
    "# Erstellt von 'leanux-cli --install-bashrc'.\n"
    "# Entfernen mit 'leanux-cli --uninstall-bashrc' oder diesen Block löschen.\n"
    "[ -f {loader} ] && . {loader}\n"
    "{end}\n"
)


def loader_path() -> Path:
    return Path(__file__).resolve().parent / "leanux.bash"


def default_bash_home() -> Path:
    env = os.environ.get("LEANUX_BASH_HOME")
    return Path(env).expanduser() if env else Path.home() / ".local" / "share" / "leanux"


def default_bashrc() -> Path:
    env = os.environ.get("LEANUX_BASHRC")
    return Path(env).expanduser() if env else Path.home() / ".bashrc"


def _state_path(bashrc: Path) -> Path:
    return bashrc.with_name(bashrc.name + ".leanux-state")


def _check_directory(fd: int, path: str) -> None:
    info = os.fstat(fd)
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid not in {0, os.getuid()}
            or (info.st_mode & 0o022 and not info.st_mode & stat.S_ISVTX)):
        raise OSError(f"Nicht vertrauenswürdiges Verzeichnis: {path}")


def _open_directory(path: Path, *, create: bool = False) -> int:
    directory = Path(os.path.abspath(path))
    fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        _check_directory(fd, "/")
        for component in directory.parts[1:]:
            try:
                next_fd = os.open(component, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            except FileNotFoundError:
                if not create:
                    raise
                try:
                    os.mkdir(component, 0o700, dir_fd=fd)
                except FileExistsError:
                    pass
                next_fd = os.open(component, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            try:
                _check_directory(next_fd, str(directory))
            except BaseException:
                os.close(next_fd)
                raise
            os.close(fd)
            fd = next_fd
        return fd
    except BaseException:
        os.close(fd)
        raise


def _open_parent(path: Path) -> int:
    return _open_directory(path.parent)


def _read_at(parent_fd: int, path: Path, *, private: bool = False) -> bytes:
    fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent_fd)
    with os.fdopen(fd, "rb") as file:
        info = os.fstat(file.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid()
                or info.st_mode & 0o022
                or (private and stat.S_IMODE(info.st_mode) & 0o077)):
            raise OSError(f"Unsichere Datei: {path}")
        return file.read()


def _read_regular(path: Path, *, private: bool = False) -> bytes:
    parent_fd = _open_parent(path)
    try:
        return _read_at(parent_fd, path, private=private)
    finally:
        os.close(parent_fd)


def _rename_noreplace(source: str, target: Path) -> None:
    libc = ctypes.CDLL(None, use_errno=True)
    try:
        rename = libc.renameat2
    except AttributeError as exc:
        raise OSError(errno.ENOSYS, "renameat2 is unavailable") from exc
    rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    rename.restype = ctypes.c_int
    if rename(-100, os.fsencode(source), -100, os.fsencode(target), 1):
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), str(target))


def _metadata(fd: int) -> dict:
    info = os.fstat(fd)
    return {"uid": info.st_uid, "gid": info.st_gid, "mode": stat.S_IMODE(info.st_mode),
            "xattrs": {key: _encoded(os.getxattr(fd, key)) for key in os.listxattr(fd)}}


def _check_state_at(parent_fd: int, path: Path, expected: bytes | None, metadata: dict | None) -> None:
    try:
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent_fd)
    except FileNotFoundError:
        if expected is None and metadata is None:
            return
        raise OSError(f"Datei wurde verändert: {path}") from None
    with os.fdopen(fd, "rb") as file:
        info = os.fstat(file.fileno())
        if (expected is None or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                or info.st_mode & 0o022
                or info.st_uid != os.getuid() or file.read() != expected
                or _metadata(file.fileno()) != metadata):
            raise OSError(f"Datei oder Metadaten wurden verändert: {path}")


def _apply_metadata(fd: int, metadata: dict) -> None:
    if metadata["uid"] != os.getuid():
        raise OSError("Unsicherer Eigentümer im Journal")
    os.fchown(fd, -1, metadata["gid"])
    os.fchmod(fd, metadata["mode"])
    desired = metadata["xattrs"]
    for key in os.listxattr(fd):
        if key not in desired:
            os.removexattr(fd, key)
    for key, value in desired.items():
        decoded = _decoded(value)
        if decoded is None:
            raise ValueError("ungültiges Attribut")
        os.setxattr(fd, key, decoded)
    if _metadata(fd) != metadata:
        raise OSError("Metadaten konnten nicht vollständig wiederhergestellt werden")


def _store(path: Path, data: bytes, expected: bytes | None) -> None:
    parent_fd = _open_parent(path)
    try:
        _store_at(parent_fd, path, data, expected)
    finally:
        os.close(parent_fd)


def _store_at(parent_fd: int, path: Path, data: bytes, expected: bytes | None) -> None:
    anchored = Path(f"/proc/self/fd/{parent_fd}") / path.name
    states = _EXPECTED_STATES.get()
    if states is not None:
        _check_state_at(parent_fd, path, expected, states[0])
    if expected is not None:
        info = os.stat(path.name, dir_fd=parent_fd, follow_symlinks=False)
        if _read_at(parent_fd, path) != expected:
            raise OSError(f"Datei wurde verändert: {path}")
        mode = stat.S_IMODE(info.st_mode)
    else:
        mode = 0o600
    fd, name = tempfile.mkstemp(prefix=".leanux-", dir=anchored.parent)
    try:
        with os.fdopen(fd, "wb") as file:
            os.fchmod(file.fileno(), mode)
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        if states is not None:
            if states[1] is None:
                raise OSError("Fehlende Zielmetadaten")
            metadata_fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW)
            try:
                _apply_metadata(metadata_fd, states[1])
                os.fsync(metadata_fd)
            finally:
                os.close(metadata_fd)
        elif expected is not None:
            os.chown(name, -1, info.st_gid, follow_symlinks=False)
            shutil.copystat(anchored, name, follow_symlinks=False)
            metadata_fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW)
            try:
                os.fsync(metadata_fd)
            finally:
                os.close(metadata_fd)
        if expected is None:
            _rename_noreplace(name, anchored)
        else:
            if states is not None:
                _check_state_at(parent_fd, path, expected, states[0])
            elif _read_at(parent_fd, path) != expected:
                raise OSError(f"Datei wurde verändert: {path}")
            os.replace(name, anchored)
    finally:
        try:
            os.unlink(name)
        except FileNotFoundError:
            pass
        except OSError as exc:
            try:
                warnings.warn(f"Temporäre Datei konnte nicht entfernt werden: {name}: {exc}")
            except Warning:
                pass


def _remove(path: Path, expected: bytes) -> None:
    parent_fd = _open_parent(path)
    try:
        states = _EXPECTED_STATES.get()
        if states is not None:
            _check_state_at(parent_fd, path, expected, states[0])
        elif _read_at(parent_fd, path) != expected:
            raise OSError(f"Datei wurde verändert: {path}")
        os.unlink(path.name, dir_fd=parent_fd)
    finally:
        os.close(parent_fd)


def _block(target: Path) -> str:
    return BLOCK_TEMPLATE.format(begin=MARKER_BEGIN, end=MARKER_END, loader=shlex.quote(str(target)))


def _read_block(bashrc: Path) -> tuple[str, str | None]:
    try:
        content = _read_regular(bashrc).decode("utf-8")
    except FileNotFoundError:
        return "", None
    lines = content.splitlines(keepends=True)
    markers = [(i, line.rstrip("\r\n")) for i, line in enumerate(lines)
               if line.strip() in {MARKER_BEGIN, MARKER_END}]
    if not markers:
        return content, None
    if len(markers) != 2 or [item[1] for item in markers] != [MARKER_BEGIN, MARKER_END]:
        raise OSError("Ungültige oder mehrdeutige Leanux-Marker.")
    start, end = markers[0][0], markers[1][0]
    return "".join(lines[:start] + lines[end + 1:]), "".join(lines[start:end + 1])


def _state(bashrc: Path) -> tuple[Path, str]:
    path = _state_path(bashrc)
    try:
        data = json.loads(_read_regular(path, private=True))
        target = Path(data["target"])
        digest = data["sha256"]
        if not target.is_absolute() or target.name != "leanux.bash" or not isinstance(digest, str):
            raise ValueError
        return target, digest
    except (ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        raise OSError("Ungültige Leanux-Verwaltungsdatei.") from exc


def _verify_target(target: Path, digest: str) -> None:
    if hashlib.sha256(_read_regular(target)).hexdigest() != digest:
        raise OSError(f"Loader wurde verändert: {target}")


def _no_symlink_parents(path: Path) -> None:
    for parent in (path, *path.parents):
        if parent.is_symlink():
            raise OSError(f"Symlink nicht erlaubt: {parent}")


def _journal_path(bashrc: Path) -> Path:
    return bashrc.with_name(bashrc.name + ".leanux-journal")


@contextmanager
def _lock(bashrc: Path):
    path = bashrc.with_name(bashrc.name + ".leanux-lock")
    parent_fd = _open_parent(path)
    try:
        fd = os.open(path.name, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=parent_fd)
    finally:
        os.close(parent_fd)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077):
            raise OSError(f"Unsichere Sperrdatei: {path}")
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def _optional_read(path: Path) -> bytes | None:
    try:
        return _read_regular(path)
    except FileNotFoundError:
        return None


def _encoded(data: bytes | None) -> str | None:
    return None if data is None else base64.b64encode(data).decode("ascii")


def _decoded(data: str | None) -> bytes | None:
    return None if data is None else base64.b64decode(data, validate=True)


def _snapshot(path: Path, expected: bytes | None) -> dict:
    result: dict = {"old": _encoded(expected), "old_meta": None}
    if expected is None:
        if _optional_read(path) is not None:
            raise OSError(f"Datei wurde verändert: {path}")
        return result
    parent_fd = _open_parent(path)
    try:
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent_fd)
        try:
            info = os.fstat(fd)
            with os.fdopen(os.dup(fd), "rb") as file:
                if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_mode & 0o022
                        or info.st_uid != os.getuid() or file.read() != expected):
                    raise OSError(f"Datei wurde verändert: {path}")
            result["old_meta"] = _metadata(fd)
        finally:
            os.close(fd)
    finally:
        os.close(parent_fd)
    return result


def _new_file_metadata(path: Path) -> dict:
    parent_fd = _open_parent(path)
    name = None
    try:
        fd, name = tempfile.mkstemp(prefix=".leanux-probe-", dir=f"/proc/self/fd/{parent_fd}")
        try:
            os.fchmod(fd, 0o600)
            return _metadata(fd)
        finally:
            os.close(fd)
    finally:
        if name is not None:
            os.unlink(name)
        os.close(parent_fd)


def _sync_dir(path: Path) -> None:
    fd = _open_parent(path / ".leanux-sync")
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _append_journal(journal: Path, entry: str) -> None:
    parent_fd = _open_parent(journal)
    try:
        fd = os.open(journal.name, os.O_RDWR | os.O_APPEND | os.O_NOFOLLOW, dir_fd=parent_fd)
        with os.fdopen(fd, "a+b") as file:
            info = os.fstat(file.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                    or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077):
                raise OSError(f"Unsicheres Journal: {journal}")
            file.write(b"\n" + entry.encode("ascii") + b"\n")
            file.flush()
            os.fsync(file.fileno())
    finally:
        os.close(parent_fd)


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("doppelter Journaleintrag")
        result[key] = value
    return result


def _validate_meta(value: object, present: bool) -> None:
    if not present:
        if value is not None:
            raise ValueError("unerwartete Metadaten")
        return
    if not isinstance(value, dict) or set(value) != {"uid", "gid", "mode", "xattrs"}:
        raise ValueError("ungültige Metadaten")
    if (any(type(value[k]) is not int or value[k] < 0 for k in ("uid", "gid", "mode"))
            or value["uid"] != os.getuid() or value["mode"] > 0o7777 or value["mode"] & 0o022
            or value["gid"] >= 0xffffffff
            or not isinstance(value["xattrs"], dict)):
        raise ValueError("ungültige Metadaten")
    for name, encoded in value["xattrs"].items():
        if not isinstance(name, str) or not name or not isinstance(encoded, str):
            raise ValueError("ungültiges Attribut")
        _decoded(encoded)


def _parse_journal(raw: bytes, bashrc: Path) -> tuple[dict, dict, list[str], list[str], bool]:
    first, separator, tail = raw.partition(b"\n")
    record = json.loads(first, object_pairs_hook=_unique_pairs)
    if (not isinstance(record, dict) or set(record) != {"version", "target", "entries"}
            or type(record["version"]) is not int or record["version"] != 2):
        raise ValueError("unbekanntes Journalformat")
    if not isinstance(record["target"], str):
        raise ValueError("ungültiger Loader-Pfad")
    target = Path(record["target"])
    if not target.is_absolute() or target.name != "leanux.bash" or str(target) != os.path.abspath(target):
        raise ValueError("ungültiger Loader-Pfad")
    paths = {"bashrc": bashrc, "state": _state_path(bashrc), "target": target}
    if len(set(paths.values())) != 3:
        raise ValueError("überlappende Pfade")
    entries = record["entries"]
    if not isinstance(entries, dict):
        raise ValueError("ungültige Einträge")
    keys = list(entries)
    if keys not in [["target", "state", "bashrc"], ["target", "state"], ["bashrc", "target", "state"]]:
        raise ValueError("unvollständige oder unbekannte Transaktion")
    for key, entry in entries.items():
        if not isinstance(entry, dict) or set(entry) != {"old", "new", "old_meta", "new_meta"}:
            raise ValueError("ungültiger Dateieintrag")
        for phase in ("old", "new"):
            value = entry[phase]
            if value is not None and not isinstance(value, str):
                raise ValueError("ungültiger Dateiinhalt")
            decoded = _decoded(value)
            _validate_meta(entry[phase + "_meta"], decoded is not None)
        if entry["new_meta"] is not None:
            if entry["old_meta"] is not None and entry["new_meta"] != entry["old_meta"]:
                raise ValueError("unpassende Zielmetadaten")
            if entry["old_meta"] is None and entry["new_meta"]["mode"] != 0o600:
                raise ValueError("unsichere neue Datei")
    if keys == ["target", "state", "bashrc"]:
        if entries["target"]["old"] is not None or entries["state"]["old"] is not None or any(entries[k]["new"] is None for k in keys):
            raise ValueError("ungültige Installation")
    elif keys == ["target", "state"]:
        if any(entries[k][phase] is None for k in keys for phase in ("old", "new")):
            raise ValueError("ungültiges Update")
    elif (any(entries[k]["old"] is None for k in keys) or entries["bashrc"]["new"] is None
          or entries["state"]["new"] is not None or entries["target"]["new"] is not None):
        raise ValueError("ungültige Deinstallation")
    for phase in ("old", "new"):
        state_data = _decoded(entries["state"][phase])
        target_data = _decoded(entries["target"][phase])
        if state_data is not None:
            state = json.loads(state_data, object_pairs_hook=_unique_pairs)
            if (not isinstance(state, dict) or set(state) != {"target", "sha256"}
                    or state["target"] != str(target) or target_data is None
                    or state["sha256"] != hashlib.sha256(target_data).hexdigest()):
                raise ValueError("unpassende Verwaltungsdatei")
    if "bashrc" in entries:
        old_rc = _decoded(entries["bashrc"]["old"])
        new_rc = _decoded(entries["bashrc"]["new"])
        block = _block(target).encode("utf-8")
        if keys[0] == "target":
            prefix = old_rc or b""
            if prefix and not prefix.endswith(b"\n"):
                prefix += b"\n"
            if new_rc != prefix + block:
                raise ValueError("unpassender Installationsblock")
        elif old_rc is None or old_rc.count(block) != 1 or old_rc.replace(block, b"", 1) != new_rc:
            raise ValueError("unpassender Deinstallationsblock")
    markers = []
    remainder = separator + tail
    while remainder:
        if not remainder.startswith(b"\n"):
            raise ValueError("beschädigter Fortschritt")
        end = remainder.find(b"\n", 1)
        if end < 0:
            raise ValueError("abgeschnittener Fortschritt")
        marker = remainder[1:end].decode("ascii")
        if not marker:
            raise ValueError("leerer Fortschritt")
        markers.append(marker)
        remainder = remainder[end + 1:]
    forward: list[str] = []
    rollback: list[str] = []
    committed = False
    for marker in markers:
        if marker == "COMMIT":
            if committed or rollback or forward != keys:
                raise ValueError("ungültiger COMMIT")
            committed = True
        elif committed:
            raise ValueError("Eintrag nach COMMIT")
        elif marker.startswith("ROLLBACK:"):
            key = marker[len("ROLLBACK:"):]
            if (key not in entries or key in rollback or keys.index(key) > len(forward)
                    or (rollback and keys.index(key) > keys.index(rollback[-1]))):
                raise ValueError("ungültiger Rollback-Fortschritt")
            rollback.append(key)
        elif rollback or len(forward) >= len(keys) or marker != keys[len(forward)]:
            raise ValueError("ungültiger Transaktionsfortschritt")
        else:
            forward.append(marker)
    return entries, paths, forward, rollback, committed


def _recover(bashrc: Path) -> None:
    journal = _journal_path(bashrc)
    try:
        raw = _read_regular(journal, private=True)
    except FileNotFoundError:
        return
    try:
        entries, paths, forward, rollback, committed = _parse_journal(raw, bashrc)
        current_states = {}
        for key, entry in entries.items():
            path = paths[key]
            _no_symlink_parents(path)
            current = _optional_read(path)
            current_meta = _snapshot(path, current)["old_meta"]
            current_state = (_encoded(current), current_meta)
            old_state = (entry["old"], entry["old_meta"])
            new_state = (entry["new"], entry["new_meta"])
            if (committed and current_state != new_state) or (not committed and current_state not in (old_state, new_state)):
                raise OSError(f"Wiederherstellungskonflikt: {path}")
            current_states[key] = current_state
        if not committed:
            keys = list(entries)
            last_rollback = keys.index(rollback[-1]) if rollback else len(keys)
            for index, key in enumerate(keys):
                entry, current_state = entries[key], current_states[key]
                old_state = (entry["old"], entry["old_meta"])
                new_state = (entry["new"], entry["new_meta"])
                if index > last_rollback or (index < last_rollback and index > len(forward)):
                    required = old_state
                elif index < last_rollback and index < len(forward):
                    required = new_state
                else:
                    continue
                if current_state != required:
                    raise OSError(f"Wiederherstellungskonflikt: {paths[key]}")
        if not committed:
            for key in reversed(list(entries)):
                entry, path = entries[key], paths[key]
                current_state = current_states[key]
                old_state = (entry["old"], entry["old_meta"])
                if current_state == old_state:
                    continue
                if key not in rollback:
                    _append_journal(journal, "ROLLBACK:" + key)
                old, current = _decoded(entry["old"]), _decoded(current_state[0])
                token = _EXPECTED_STATES.set((current_state[1], entry["old_meta"]))
                try:
                    if old is None:
                        if current is None:
                            raise OSError(f"Datei fehlt: {path}")
                        _remove(path, current)
                    else:
                        _store(path, old, current)
                finally:
                    _EXPECTED_STATES.reset(token)
                _sync_dir(path.parent)
        _remove(journal, _read_regular(journal, private=True))
        _sync_dir(journal.parent)
    except (ValueError, KeyError, TypeError, UnicodeError, OverflowError) as exc:
        raise OSError(f"Ungültiges Wiederherstellungsjournal: {journal}") from exc


def _transaction(bashrc: Path, target: Path, changes: list[tuple[str, Path, bytes | None, bytes | None]]) -> None:
    entries = {}
    for key, path, old, new in changes:
        entry = _snapshot(path, old)
        entry["new"] = _encoded(new)
        entry["new_meta"] = (None if new is None else
                             entry["old_meta"] if old is not None else _new_file_metadata(path))
        entries[key] = entry
    journal = _journal_path(bashrc)
    data = json.dumps({"version": 2, "target": str(target), "entries": entries}).encode("utf-8")
    _parse_journal(data, bashrc)
    _store(journal, data, None)
    _sync_dir(journal.parent)
    try:
        for key, path, old, new in changes:
            token = _EXPECTED_STATES.set((entries[key]["old_meta"], entries[key]["new_meta"]))
            try:
                if new is None:
                    if old is None:
                        raise OSError(f"Datei fehlt: {path}")
                    _remove(path, old)
                else:
                    _store(path, new, old)
            finally:
                _EXPECTED_STATES.reset(token)
            _sync_dir(path.parent)
            _append_journal(journal, key)
        _append_journal(journal, "COMMIT")
    except Exception as exc:
        try:
            _recover(bashrc)
        except Exception as rollback_error:
            exc.add_note(f"Rollback fehlgeschlagen: {rollback_error}; Journal: {journal}")
        raise
    try:
        _recover(bashrc)
    except OSError as exc:
        raise OSError(f"Änderungen abgeschlossen, Journalbereinigung fehlgeschlagen: {journal}: {exc}") from exc


def _install(bashrc: Path, loader_src: Path, target_dir: Path) -> str:
    if not loader_src.is_file():
        raise FileNotFoundError(f"Bash-Integrationsdatei nicht gefunden: {loader_src}")
    _no_symlink_parents(bashrc)
    _no_symlink_parents(target_dir)
    content, existing_block = _read_block(bashrc)
    target = Path(os.path.abspath(target_dir / "leanux.bash"))
    state_path = _state_path(bashrc)
    data = loader_src.read_bytes()
    if existing_block is not None:
        recorded, digest = _state(bashrc)
        if recorded != target or existing_block != _block(recorded):
            raise OSError("Leanux-Block oder Loader-Pfad wurde verändert.")
        _verify_target(recorded, digest)
    elif state_path.exists() or state_path.is_symlink():
        raise OSError("Unerwartete Leanux-Verwaltungsdatei.")

    os.close(_open_directory(target_dir, create=True))
    new_state = json.dumps({"target": str(target), "sha256": hashlib.sha256(data).hexdigest()}).encode("utf-8")
    if existing_block is None:
        original = content.encode("utf-8") if bashrc.exists() else None
        if content and not content.endswith("\n"):
            content += "\n"
        new_content = (content + _block(target)).encode("utf-8")
        _transaction(bashrc, target, [
            ("target", target, None, data),
            ("state", state_path, None, new_state),
            ("bashrc", bashrc, original, new_content),
        ])
        return "installed"

    old_data = _read_regular(target)
    if hashlib.sha256(old_data).hexdigest() != digest:
        raise OSError(f"Loader wurde verändert: {target}")
    old_state = _read_regular(state_path)
    _transaction(bashrc, target, [
        ("target", target, old_data, data),
        ("state", state_path, old_state, new_state),
    ])
    return "already_installed"


def _uninstall(bashrc: Path, target_dir: Path | None = None) -> str:
    _no_symlink_parents(bashrc)
    original = _read_regular(bashrc) if bashrc.exists() else None
    content, existing_block = _read_block(bashrc)
    if existing_block is None:
        return "not_installed"
    if original is None:
        raise OSError("Bash-Konfiguration wurde verändert.")
    target, digest = _state(bashrc)
    _no_symlink_parents(target)
    if existing_block != _block(target):
        raise OSError("Leanux-Block oder Loader-Pfad wurde verändert.")
    _verify_target(target, digest)
    state_path = _state_path(bashrc)
    state_data = _read_regular(state_path)
    target_data = _read_regular(target)
    if hashlib.sha256(target_data).hexdigest() != digest:
        raise OSError(f"Loader wurde verändert: {target}")
    new_content = content.encode("utf-8")
    _transaction(bashrc, target, [
        ("bashrc", bashrc, original, new_content),
        ("target", target, target_data, None),
        ("state", state_path, state_data, None),
    ])
    return "removed"


def install(bashrc: Path, loader_src: Path, target_dir: Path) -> str:
    bashrc = Path(os.path.abspath(bashrc))
    _no_symlink_parents(bashrc)
    os.close(_open_directory(bashrc.parent, create=True))
    with _lock(bashrc):
        _recover(bashrc)
        return _install(bashrc, loader_src, target_dir)


def uninstall(bashrc: Path, target_dir: Path | None = None) -> str:
    bashrc = Path(os.path.abspath(bashrc))
    _no_symlink_parents(bashrc)
    if not bashrc.parent.exists():
        return "not_installed"
    with _lock(bashrc):
        _recover(bashrc)
        return _uninstall(bashrc, target_dir)
