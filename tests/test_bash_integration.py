"""Integrationstests für die Bash-Readline-Integration (P0.3).

Die PTY-Tests starten einen **echten interaktiven Bash-Prozess** über
pty.fork, sourcen den Loader und senden Tastenfolgen (Anfrage + Hotkey).
Geprüft wird das beobachtbare Terminalverhalten: eingefügte Befehle,
Cursorposition, Bewahrung der Eingabe bei Fehlerfällen und die Tatsache,
dass generierte Befehle niemals automatisch ausgeführt werden.

Der 'leanux-cli'-Aufruf wird über LEANUX_CLI auf deterministische
Fake-Skripte umgelenkt (kein Netz, keine API, keine API-Keys).
"""

import os
import pty
import select
import shutil
import signal
import subprocess
import tempfile
import textwrap
import time
from pathlib import Path

import pytest

LOADER = (
    Path(__file__).resolve().parent.parent / "src" / "leanux" / "leanux.bash"
)
PROMPT = "@P@ "

BASH_MAJOR = 0
try:
    _version = subprocess.run(
        ["bash", "-c", "echo ${BASH_VERSINFO[0]}"],
        capture_output=True,
        text=True,
        timeout=5,
        check=True,
    )
    BASH_MAJOR = int(_version.stdout.strip())
except (OSError, subprocess.SubprocessError, ValueError):
    BASH_MAJOR = 0

pytestmark = [
    pytest.mark.skipif(
        os.name != "posix", reason="PTY-Integrationstests benötigen POSIX"
    ),
    pytest.mark.skipif(
        BASH_MAJOR < 4,
        reason=f"bash >= 4.0 erforderlich (gefunden: {BASH_MAJOR}) – "
        "READLINE_LINE/READLINE_POINT fehlen",
    ),
]


def _write_script(path: Path, body: str) -> Path:
    path.write_text(textwrap.dedent(body), encoding="utf-8")
    path.chmod(0o755)
    return path


class FakeCli:
    """Deterministische Fake-CLIs für alle Exit-Code-Fälle."""

    def __init__(self, root: Path):
        self.root = root
        self.bin_dir = root / "bin"
        self.bin_dir.mkdir(parents=True, exist_ok=True)
        self.invoked = root / "invoked.marker"
        self.executed = root / "executed.marker"
        self.argv = root / "argv.txt"

        self.ok = _write_script(
            self.bin_dir / "fake_ok",
            """\
            #!/usr/bin/env bash
            : > "$P03_INVOKED"
            printf '%s\\n' "touch '$P03_EXECUTED' && echo P03_EXECUTED_DONE"
            """,
        )
        self.error = _write_script(
            self.bin_dir / "fake_error",
            """\
            #!/usr/bin/env bash
            : > "$P03_INVOKED"
            printf '%s\\n' 'Fehler: simulierter Providerfehler' >&2
            exit 1
            """,
        )
        self.config = _write_script(
            self.bin_dir / "fake_config",
            """\
            #!/usr/bin/env bash
            : > "$P03_INVOKED"
            printf '%s\\n' 'Konfigurationsfehler: simuliert' >&2
            exit 2
            """,
        )
        self.clarification = _write_script(
            self.bin_dir / "fake_clarification",
            """\
            #!/usr/bin/env bash
            : > "$P03_INVOKED"
            printf '%s\\n' 'Rückfrage: Welches Verzeichnis soll durchsucht werden?' >&2
            exit 3
            """,
        )
        self.declined = _write_script(
            self.bin_dir / "fake_declined",
            """\
            #!/usr/bin/env bash
            : > "$P03_INVOKED"
            printf '%s\\n' 'Abgelehnt: simuliert unsicher' >&2
            exit 4
            """,
        )
        self.interrupted = _write_script(
            self.bin_dir / "fake_interrupted",
            """\
            #!/usr/bin/env bash
            : > "$P03_INVOKED"
            exit 130
            """,
        )
        self.argv_recorder = _write_script(
            self.bin_dir / "fake_argv",
            """\
            #!/usr/bin/env bash
            : > "$P03_INVOKED"
            printf '%s' "$2" > "$P03_ARGV"
            printf '%s\\n' 'echo QUOTED_INSERT_OK'
            """,
        )
        self.empty_success = _write_script(
            self.bin_dir / "fake_empty",
            """\
            #!/usr/bin/env bash
            : > "$P03_INVOKED"
            exit 0
            """,
        )
        self.multiline = _write_script(
            self.bin_dir / "fake_multiline",
            """\
            #!/usr/bin/env bash
            : > "$P03_INVOKED"
            printf '%s\\n' 'echo eins' 'echo zwei'
            """,
        )

    def env(self, cli: Path) -> dict:
        return {
            "LEANUX_CLI": str(cli),
            "P03_INVOKED": str(self.invoked),
            "P03_EXECUTED": str(self.executed),
            "P03_ARGV": str(self.argv),
        }


class InteractiveBash:
    """Echte interaktive Bash-Sitzung auf einer PTY."""

    def __init__(self, env_extra=None):
        self.home = Path(tempfile.mkdtemp(prefix="leanux-pty-home-"))
        env = {
            "PATH": "/usr/bin:/bin",
            "TERM": "xterm-256color",
            "PS1": PROMPT,
            "LANG": "C.UTF-8",
            "HOME": str(self.home),
            "HISTFILE": str(self.home / ".bash_history"),
        }
        if env_extra:
            env.update(env_extra)

        pid, fd = pty.fork()
        if pid == 0:  # Kind: exec ersetzt den Prozess
            try:
                os.execve(
                    "/bin/bash", ["/bin/bash", "--noprofile", "--norc", "-i"], env
                )
            except Exception:
                os._exit(127)

        self.pid = pid
        self.fd = fd
        self.buffer = ""
        self.expect(PROMPT, timeout=10.0)

    def send(self, data: str) -> None:
        os.write(self.fd, data.encode("utf-8"))

    def _read_available(self, timeout: float) -> bool:
        ready, _, _ = select.select([self.fd], [], [], timeout)
        if not ready:
            return False
        try:
            chunk = os.read(self.fd, 65536)
        except OSError:
            return False
        if not chunk:
            return False
        self.buffer += chunk.decode("utf-8", errors="replace")
        return True

    def expect(self, pattern: str, timeout: float = 5.0, since: int | None = None) -> str:
        start = len(self.buffer) if since is None else since
        deadline = time.monotonic() + timeout
        while pattern not in self.buffer[start:]:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not self._read_available(min(remaining, 0.25)):
                tail = self.buffer[-400:].replace("\r\n", "\n")
                raise AssertionError(
                    f"Erwartet '{pattern}' nicht gefunden (Timeout {timeout}s). "
                    f"Letzte Ausgabe:\n{tail}"
                )
        return self.buffer

    def mark(self) -> int:
        """Pufferposition für expects ab diesem Punkt zurückgeben."""
        return len(self.buffer)

    def drain(self, timeout: float = 0.5) -> str:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self._read_available(0.1)
        return self.buffer

    def close(self):
        try:
            os.kill(self.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        try:
            os.waitpid(self.pid, 0)
        except ChildProcessError:
            pass
        try:
            os.close(self.fd)
        except OSError:
            pass
        shutil.rmtree(self.home, ignore_errors=True)


@pytest.fixture
def fakes(tmp_path):
    return FakeCli(tmp_path)


@pytest.fixture
def term():
    session = InteractiveBash()
    yield session
    session.close()


def _source(term: InteractiveBash) -> None:
    term.send(f"source {LOADER}\n")
    term.expect(PROMPT)


def _wait_file(path: Path, timeout: float = 5.0) -> bool:
    """Wartet, bis eine Datei existiert (Ausführung von Nebeneffekten)."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.exists():
            return True
        time.sleep(0.05)
    return False


def _use_cli(term: InteractiveBash, fakes: FakeCli, cli: Path) -> None:
    """Exportiert LEANUX_CLI und alle Marker-Pfade in der Shell-Sitzung."""
    exports = " ".join(
        f"{name}={value}" for name, value in fakes.env(cli).items()
    )
    term.send(f"export {exports}\n")
    term.expect(PROMPT)


def test_loader_bash_syntax():
    result = subprocess.run(
        ["bash", "-n", str(LOADER)], capture_output=True, text=True, timeout=10
    )
    assert result.returncode == 0, result.stderr


def test_loader_sourcing_is_setu_safe():
    result = subprocess.run(
        [
            "bash",
            "-c",
            f"set -u; source {LOADER}; declare -F __leanux_invoke; "
            "declare -F leanux-bind; declare -F leanux-unbind; declare -F leanux-rebind",
        ],
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr
    defined = result.stdout.split()
    for name in (
        "__leanux_invoke",
        "leanux-bind",
        "leanux-unbind",
        "leanux-rebind",
    ):
        assert name in defined


def test_hotkey_inserts_command_and_waits_for_enter(term, fakes):
    _use_cli(term, fakes, fakes.ok)
    _source(term)

    pos = term.mark()
    term.send("Zeige RAM-Belegung")
    term.send("\x07")  # Ctrl-G, Standard-Hotkey
    term.expect("touch", timeout=8.0, since=pos)

    # Die CLI wurde aufgerufen …
    assert fakes.invoked.is_file()
    # … aber der generierte Befehl wurde NICHT ausgeführt.
    assert not fakes.executed.exists()
    # Der Befehl steht editierbar in der Eingabezeile.

    term.send("\r")  # Nutzer führt explizit aus
    assert _wait_file(fakes.executed)
    term.expect("P03_EXECUTED_DONE", timeout=8.0, since=pos)


def test_cursor_is_positioned_at_line_end(term, fakes):
    # Der Fake liefert einen kurzen, deterministischen echo-Befehl.
    probe = _write_script(
        fakes.bin_dir / "fake_cursor",
        """\
        #!/usr/bin/env bash
        printf '%s\\n' "echo abcEND"
        """,
    )
    _use_cli(term, fakes, probe)
    _source(term)

    term.send("Anfrage")
    term.send("\x07")
    term.expect("abcEND", timeout=8.0)

    # Steht der Cursor am Zeilenende, wird 'X' ANgehängt: der ausgeführte
    # Befehl ist 'echo abcENDX' mit Ausgabe 'abcENDX'. Würde der Cursor am
    # Zeilenanfang stehen, wäre die Ausgabe 'Xecho abcEND'.
    term.send("X")
    term.send("\r")
    term.expect("abcENDX", timeout=8.0)
    assert "Xecho abcEND" not in term.buffer


def test_general_error_preserves_input(term, fakes):
    _use_cli(term, fakes, fakes.error)
    _source(term)

    term.send("Zeige RAM-Belegung")
    term.send("\x07")
    term.expect("Fehler: simulierter Providerfehler", timeout=8.0)

    assert not fakes.executed.exists()
    term.send("\r")
    term.expect("command not found", timeout=8.0)
    assert "Zeige" in term.buffer  # ursprüngliche Eingabe stand noch in der Zeile


def test_clarification_preserves_input(term, fakes):
    _use_cli(term, fakes, fakes.clarification)
    _source(term)

    term.send("Suche große Dateien")
    term.send("\x07")
    term.expect("Rückfrage: Welches Verzeichnis", timeout=8.0)

    assert not fakes.executed.exists()
    term.send("\r")
    term.expect("command not found", timeout=8.0)


def test_declined_preserves_input(term, fakes):
    _use_cli(term, fakes, fakes.declined)
    _source(term)

    term.send("Formatiere die Festplatte")
    term.send("\x07")
    term.expect("Abgelehnt: simuliert unsicher", timeout=8.0)

    assert not fakes.executed.exists()
    term.send("\r")
    term.expect("command not found", timeout=8.0)


def test_config_error_preserves_input(term, fakes):
    _use_cli(term, fakes, fakes.config)
    _source(term)

    term.send("Zeige RAM-Belegung")
    term.send("\x07")
    term.expect("Konfigurationsfehler: simuliert", timeout=8.0)

    term.send("\r")
    term.expect("command not found", timeout=8.0)


def test_interrupted_process_preserves_input(term, fakes):
    _use_cli(term, fakes, fakes.interrupted)
    _source(term)

    term.send("Zeige RAM-Belegung")
    term.send("\x07")
    term.drain(1.0)

    assert fakes.invoked.is_file()
    assert not fakes.executed.exists()
    # Keine Python-Tracebacks oder Bash-Fehlermeldungen im Terminal:
    assert "Traceback" not in term.buffer
    term.send("\r")
    term.expect("command not found", timeout=8.0)


def test_cli_path_not_found_shows_hint_and_preserves_input(term, fakes):
    term.send("export LEANUX_CLI=/nonexistent/leanux-cli\n")
    term.expect(PROMPT)
    _source(term)
    term.send("Zeige RAM-Belegung")
    term.send("\x07")
    term.expect("CLI-Pfad nicht gefunden", timeout=8.0)

    term.send("\r")
    term.expect("command not found", timeout=8.0)


def test_empty_input_does_not_invoke_cli(term, fakes):
    _use_cli(term, fakes, fakes.ok)
    _source(term)

    term.send("\x07")  # Hotkey bei leerer Zeile
    term.drain(1.0)

    assert not fakes.invoked.exists()
    term.send("echo STILL_ALIVE\r")
    term.expect("STILL_ALIVE", timeout=8.0)


def test_whitespace_only_input_does_not_invoke_cli(term, fakes):
    _use_cli(term, fakes, fakes.ok)
    _source(term)

    term.send("   ")
    term.send("\x07")
    term.drain(1.0)

    assert not fakes.invoked.exists()
    term.send("echo STILL_ALIVE\r")
    term.expect("STILL_ALIVE", timeout=8.0)


def test_special_characters_reach_cli_verbatim(term, fakes):
    _use_cli(term, fakes, fakes.argv_recorder)
    _source(term)

    request = 'suche "alte logs" in ~/Verz'
    term.send(request)
    term.send("\x07")
    term.expect("QUOTED_INSERT_OK", timeout=8.0)

    recorded = fakes.argv.read_text(encoding="utf-8")
    assert recorded == request

    term.send("\r")
    term.expect("QUOTED_INSERT_OK", timeout=8.0)


def test_request_starting_with_dash_reaches_cli_unparsed(term, fakes):
    _use_cli(term, fakes, fakes.argv_recorder)
    _source(term)

    request = "-n teste alles"
    term.send(request)
    term.send("\x07")
    term.expect("QUOTED_INSERT_OK", timeout=8.0)

    assert fakes.argv.read_text(encoding="utf-8") == request


def test_empty_success_output_is_rejected(term, fakes):
    _use_cli(term, fakes, fakes.empty_success)
    _source(term)

    term.send("Zeige RAM-Belegung")
    term.send("\x07")
    term.expect("keine Ausgabe", timeout=8.0)

    term.send("\r")
    term.expect("command not found", timeout=8.0)


def test_multiline_success_output_is_rejected(term, fakes):
    _use_cli(term, fakes, fakes.multiline)
    _source(term)

    term.send("Zeige RAM-Belegung")
    term.send("\x07")
    term.expect("mehrere Zeilen", timeout=8.0)

    term.send("\r")
    term.expect("command not found", timeout=8.0)


def test_runtime_cli_switch_is_honoured(term, fakes):
    _use_cli(term, fakes, fakes.ok)
    _source(term)

    term.send("Erste Anfrage")
    term.send("\x07")
    term.expect("P03_EXECUTED_DONE", timeout=8.0)

    # Eingefügten Befehl ausführen, damit die Zeile wieder leer ist.
    term.send("\r")
    term.expect(PROMPT)
    term.drain(0.3)

    # LEANUX_CLI wird zur Laufzeit gelesen – Umschalten wirkt sofort.
    _use_cli(term, fakes, fakes.error)
    term.send("Zweite Anfrage")
    term.send("\x07")
    term.expect("Fehler: simulierter Providerfehler", timeout=8.0)


def test_hotkey_registration_unregistration_and_rebind(term, fakes):
    _use_cli(term, fakes, fakes.ok)
    _source(term)

    # Registrierung: Der Hotkey ruft die CLI auf (Marker durch den Fake).
    pos = term.mark()
    term.send("Registrierte Anfrage")
    term.send("\x07")
    term.expect("P03_EXECUTED_DONE", timeout=8.0, since=pos)
    assert fakes.invoked.is_file()

    # Zeile leeren (Befehl ausführen), damit die nächsten Schritte sauber sind.
    term.send("\r")
    term.drain(0.5)
    fakes.executed.unlink(missing_ok=True)
    fakes.invoked.unlink(missing_ok=True)

    # Unbindung: Hotkey löst nichts mehr aus.
    term.send("leanux-unbind\n")
    term.expect(PROMPT)
    term.drain(0.3)

    term.send("Ungebundene Anfrage")
    term.send("\x07")
    term.drain(1.0)
    assert not fakes.invoked.exists()
    assert not fakes.executed.exists()

    # Shell weiterhin intakt: Zeile leeren und normal weiterarbeiten.
    term.send("echo UNBOUND_OK\r")
    term.expect("UNBOUND_OK", timeout=8.0)

    # Rebind auf eine neue Sequenz: Ctrl-T löst aus.
    term.send("leanux-rebind '\\C-t'\n")
    term.expect(PROMPT)
    term.drain(0.3)

    term.send("Neue Anfrage")
    term.send("\x14")  # Ctrl-T
    pos = len(term.buffer)
    term.expect("P03_EXECUTED_DONE", timeout=8.0, since=pos)
    assert _wait_file(fakes.invoked)


def test_normal_bash_behaviour_unaffected(term, fakes):
    _source(term)

    # Normale Ausführung funktioniert weiterhin.
    mark = term.mark()
    term.send("echo hello_plain\r")
    term.expect("hello_plain", timeout=8.0, since=mark)
    term.expect(PROMPT, since=mark)

    # Readline-History funktioniert weiterhin (Ctrl-P wiederholt).
    mark = term.mark()
    term.send("echo hist_probe_42\r")
    term.expect("hist_probe_42", timeout=8.0, since=mark)
    term.expect(PROMPT, since=mark)
    term.send("\x10")  # Ctrl-P: vorheriger History-Eintrag
    term.send("\r")
    term.expect("hist_probe_42", timeout=8.0)

    # Kein versehentliches Ausführen ohne Enter:
    assert not fakes.executed.exists()


def test_existing_line_is_replaced_not_appended(term, fakes):
    _use_cli(term, fakes, fakes.ok)
    _source(term)

    term.send("alter kram der ersetzt wird")
    term.send("\x07")
    term.expect("P03_EXECUTED_DONE", timeout=8.0)

    # Der generierte Befehl hat die Zeile ersetzt: Enter führt den neuen
    # Befehl aus, nicht den alten Text (kein 'command not found').
    term.send("\r")
    term.expect("P03_EXECUTED_DONE", timeout=8.0)
    assert "command not found" not in term.buffer.split("alter kram")[-1]


def test_invoke_handles_error_with_errexit():
    result = subprocess.run(
        ['bash', '-c', f'set -e; source "{LOADER}"; LEANUX_CLI=false; READLINE_LINE=keep; __leanux_invoke; printf "%s" "$READLINE_LINE"'],
        capture_output=True, text=True, timeout=5,
    )
    assert result.returncode == 0
    assert result.stdout == 'keep'
