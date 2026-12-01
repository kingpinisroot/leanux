"""Terminal-Entry-Point für Leanux QuickCommand.

Wandelt eine natürlichsprachliche Anfrage in genau einen Bash-Befehl um.
Der Befehl wird ausschließlich ausgegeben (stdout), niemals ausgeführt.

Modi:
- Einmalaufruf:  leanux-cli <Anfrage ...>   → Befehl auf stdout, Exit-Code 0
- Interaktiv:    leanux-cli                 → Eingabe mit Readline-History, Ctrl-D beendet
- Verwaltung:    --bash-integration-path / --install-bashrc / --uninstall-bashrc

Exit-Codes:
- 0   Befehl generiert
- 1   Fehler bei Generierung oder Validierung
- 2   Konfigurationsfehler
- 3   Rückfrage (clarification) des Modells
- 4   Ablehnung (declined) des Modells
- 130 Abbruch durch Ctrl-C (Einmal- und interaktiver Modus)
"""

import argparse
import atexit
import os
import stat
import tempfile
import readline  # noqa: F401 – aktiviert Zeilenbearbeitung und History für input()
import sys
from pathlib import Path

from leanux import bashrc
from leanux.config import CONFIG_PATH, load_config
from leanux.errors import LeanuxError
from leanux.generator import CommandGenerator
from leanux.provider import OpenAICompatibleProvider

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_CONFIG = 2
EXIT_CLARIFICATION = 3
EXIT_DECLINED = 4
EXIT_INTERRUPTED = 130

HISTORY_LENGTH = 500
PROMPT = "leanux> "

HISTORY_DIR = Path.home() / ".cache" / "leanux"
HISTORY_PATH = HISTORY_DIR / "history"

EXIT_CODE_HELP = (
    "Exit-Codes: 0 Befehl, 1 Fehler, 2 Konfiguration, "
    "3 Rückfrage, 4 Ablehnung, 130 Abbruch (Ctrl-C). "
    "Ohne Argumente startet der interaktive Modus (beenden mit Ctrl-D)."
)


def build_generator(config_path: Path | None = None) -> CommandGenerator:
    """Baut die Generator-Pipeline aus der bestehenden Core-Architektur."""
    config = load_config(config_path if config_path is not None else CONFIG_PATH)
    provider = OpenAICompatibleProvider(config)
    return CommandGenerator(provider)


def _history_fd(path: Path, flags: int) -> int:
    fd = os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK)
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1:
        os.close(fd)
        raise OSError("Unsichere History-Datei")
    os.fchmod(fd, 0o600)
    return fd


def _load_history(path: Path = HISTORY_PATH) -> None:
    try:
        fd = _history_fd(path, os.O_RDONLY)
        try:
            readline.read_history_file(f"/proc/self/fd/{fd}")
        finally:
            os.close(fd)
    except OSError:
        pass
    readline.set_history_length(HISTORY_LENGTH)


def _save_history(path: Path = HISTORY_PATH) -> None:
    temp_path = None
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        dir_fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            info = os.fstat(dir_fd)
            if info.st_uid != os.getuid():
                raise OSError("Unsicheres History-Verzeichnis")
            os.fchmod(dir_fd, 0o700)
        finally:
            os.close(dir_fd)
        try:
            fd = _history_fd(path, os.O_RDONLY)
        except FileNotFoundError:
            pass
        else:
            os.close(fd)
        fd, name = tempfile.mkstemp(prefix=".history-", dir=path.parent)
        temp_path = Path(name)
        try:
            readline.write_history_file(f"/proc/self/fd/{fd}")
        finally:
            os.close(fd)
        os.replace(temp_path, path)
        temp_path = None
    except OSError:
        pass
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def _print_result(result) -> int:
    """Gibt das Ergebnis aus. Nur echte Befehle gehen auf stdout."""
    if result.kind == "command":
        print(result.content)
        return EXIT_OK

    if result.kind == "clarification":
        print(f"Rückfrage: {result.content}", file=sys.stderr)
        return EXIT_CLARIFICATION

    if result.kind == "declined":
        print(f"Abgelehnt: {result.content}", file=sys.stderr)
        return EXIT_DECLINED

    print(
        f"Fehler: unbekannter Antworttyp {result.kind!r}.",
        file=sys.stderr,
    )
    return EXIT_ERROR


def _request(generator: CommandGenerator, prompt: str) -> int:
    return _print_result(generator.generate(prompt))


def _parse_args(argv):
    parser = argparse.ArgumentParser(
        prog="leanux-cli",
        description=(
            "Leanux QuickCommand: natürliche Sprache → ein Bash-Befehl. "
            "Der Befehl wird nur ausgegeben und nie ausgeführt."
        ),
        epilog=EXIT_CODE_HELP,
    )
    parser.add_argument(
        "prompt",
        nargs="*",
        help="Anfrage in natürlicher Sprache (ohne Argumente: interaktiver Modus)",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help=f"Pfad zur Konfigurationsdatei (Standard: {CONFIG_PATH})",
    )

    bash_group = parser.add_mutually_exclusive_group()
    bash_group.add_argument(
        "--bash-integration-path",
        action="store_true",
        help="gibt den Pfad der Bash-Integrationsdatei (leanux.bash) aus und beendet sich",
    )
    bash_group.add_argument(
        "--install-bashrc",
        action="store_true",
        help="installiert die Bash-Integration (Loader-Kopie + markierter Block in der Bash-Konfiguration)",
    )
    bash_group.add_argument(
        "--uninstall-bashrc",
        action="store_true",
        help="entfernt den markierten Block aus der Bash-Konfiguration und die Loader-Kopie",
    )
    parser.add_argument(
        "--bash-home",
        type=Path,
        default=None,
        help="Zielverzeichnis der Loader-Kopie (Standard: $LEANUX_BASH_HOME oder ~/.local/share/leanux)",
    )
    parser.add_argument(
        "--bashrc",
        type=Path,
        default=None,
        help="zu bearbeitende Bash-Konfigurationsdatei (Standard: $LEANUX_BASHRC oder ~/.bashrc)",
    )
    return parser.parse_args(argv)


def _handle_bash_flags(args) -> int | None:
    """Führt die Verwaltungs-Flags aus; None = kein Verwaltungs-Flag gesetzt."""
    if not (
        args.bash_integration_path
        or args.install_bashrc
        or args.uninstall_bashrc
    ):
        return None

    if args.bash_integration_path:
        path = bashrc.loader_path()
        if not path.is_file():
            print(
                f"Fehler: Bash-Integrationsdatei fehlt: {path}",
                file=sys.stderr,
            )
            return EXIT_ERROR
        print(path)
        return EXIT_OK

    target_dir = args.bash_home or bashrc.default_bash_home()
    bashrc_path = args.bashrc or bashrc.default_bashrc()

    try:
        if args.install_bashrc:
            status = bashrc.install(bashrc_path, bashrc.loader_path(), target_dir)
        else:
            status = bashrc.uninstall(
                bashrc_path, args.bash_home
            )
    except (OSError, FileNotFoundError) as exc:
        print(f"Fehler: {exc}", file=sys.stderr)
        for note in getattr(exc, "__notes__", ()):
            print(note, file=sys.stderr)
        return EXIT_ERROR

    if args.install_bashrc:
        if status == "installed":
            print(f"Bash-Integration installiert: {bashrc_path}")
            print(
                f"Loader-Kopie: {target_dir / 'leanux.bash'} – "
                "Neues Terminal öffnen oder 'source ~/.bashrc' ausführen."
            )
        else:
            print(
                "Bash-Integration ist bereits installiert; "
                "Loader-Kopie wurde aktualisiert."
            )
    else:
        if status == "removed":
            print(f"Bash-Integration entfernt: {bashrc_path}")
        else:
            print(
                "Keine Installation gefunden; Bash-Konfiguration wurde nicht verändert."
            )

    return EXIT_OK


def _run_interactive(generator: CommandGenerator) -> int:
    print(
        "Leanux QuickCommand – Beschreibe, was du erreichen willst. "
        "Beenden: Ctrl-D, Abbrechen: Ctrl-C.",
        file=sys.stderr,
    )
    _load_history()
    atexit.register(_save_history)

    while True:
        try:
            line = input(PROMPT)
        except EOFError:
            print()
            return EXIT_OK
        except KeyboardInterrupt:
            print(file=sys.stderr)
            return EXIT_INTERRUPTED

        prompt = line.strip()

        if not prompt:
            continue

        try:
            _request(generator, prompt)
        except LeanuxError as exc:
            print(f"Fehler: {exc}", file=sys.stderr)
        except KeyboardInterrupt:
            print("\nAbgebrochen.", file=sys.stderr)


def main(argv=None, generator: CommandGenerator | None = None) -> int:
    args = _parse_args(argv)

    bash_result = _handle_bash_flags(args)
    if bash_result is not None:
        return bash_result

    if generator is None:
        try:
            generator = build_generator(args.config)
        except LeanuxError as exc:
            expected_config = (
                args.config if args.config is not None else CONFIG_PATH
            )
            print(f"Konfigurationsfehler: {exc}", file=sys.stderr)
            print(
                f"Erwartete Konfigurationsdatei: {expected_config}",
                file=sys.stderr,
            )
            return EXIT_CONFIG

    prompt = " ".join(args.prompt).strip()

    if prompt:
        try:
            return _request(generator, prompt)
        except LeanuxError as exc:
            print(f"Fehler: {exc}", file=sys.stderr)
            return EXIT_ERROR
        except KeyboardInterrupt:
            # Dokumentierter Vertrag: Exit-Code 130 ohne Traceback,
            # damit die Bash-Integration sauber abbrechen kann.
            print("\nAbgebrochen.", file=sys.stderr)
            return EXIT_INTERRUPTED

    return _run_interactive(generator)


if __name__ == "__main__":
    raise SystemExit(main())
