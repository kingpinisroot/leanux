import builtins
from pathlib import Path

import pytest

from leanux import bashrc, cli
from leanux.command import CommandResult
from leanux.errors import (
    CommandValidationError,
    ConfigurationError,
    ProviderError,
)


class FakeGenerator:
    def __init__(self, result=None, error=None):
        self.result = result
        self.error = error
        self.prompts = []

    def generate(self, prompt):
        self.prompts.append(prompt)

        if self.error is not None:
            raise self.error

        return self.result


def test_oneshot_prints_command_to_stdout(capsys):
    generator = FakeGenerator(result=CommandResult("command", "free -h"))

    exit_code = cli.main(["Zeige", "RAM-Belegung"], generator=generator)

    captured = capsys.readouterr()
    assert exit_code == cli.EXIT_OK
    assert captured.out == "free -h\n"
    assert captured.err == ""
    assert generator.prompts == ["Zeige RAM-Belegung"]


def test_oneshot_prints_exactly_one_line_per_call(capsys):
    generator = FakeGenerator(result=CommandResult("command", "free -h"))

    cli.main(["Zeige RAM"], generator=generator)
    cli.main(["Zeige Festplatte"], generator=generator)

    captured = capsys.readouterr()
    assert captured.out == "free -h\nfree -h\n"
    assert captured.err == ""


def test_oneshot_clarification_goes_to_stderr(capsys):
    generator = FakeGenerator(
        result=CommandResult("clarification", "Welches Verzeichnis?")
    )

    exit_code = cli.main(["Suche Dateien"], generator=generator)

    captured = capsys.readouterr()
    assert exit_code == cli.EXIT_CLARIFICATION
    assert captured.out == ""
    assert "Welches Verzeichnis?" in captured.err
    assert "Rückfrage" in captured.err


def test_oneshot_declined_goes_to_stderr(capsys):
    generator = FakeGenerator(
        result=CommandResult("declined", "Formatieren ist destruktiv.")
    )

    exit_code = cli.main(["Formatiere die Platte"], generator=generator)

    captured = capsys.readouterr()
    assert exit_code == cli.EXIT_DECLINED
    assert captured.out == ""
    assert "Formatieren ist destruktiv." in captured.err
    assert "Abgelehnt" in captured.err


def test_oneshot_provider_error_goes_to_stderr(capsys):
    generator = FakeGenerator(error=ProviderError("Provider unreachable"))

    exit_code = cli.main(["Zeige RAM"], generator=generator)

    captured = capsys.readouterr()
    assert exit_code == cli.EXIT_ERROR
    assert captured.out == ""
    assert "Provider unreachable" in captured.err


def test_oneshot_validation_error_goes_to_stderr(capsys):
    generator = FakeGenerator(
        error=CommandValidationError("Potentially destructive command blocked: rm")
    )

    exit_code = cli.main(["Lösche alles"], generator=generator)

    captured = capsys.readouterr()
    assert exit_code == cli.EXIT_ERROR
    assert captured.out == ""
    assert "Potentially destructive" in captured.err


def test_missing_configuration_reports_exit_code_two(capsys, monkeypatch):
    def broken_build(_config_path):
        raise ConfigurationError("Configuration not found")

    monkeypatch.setattr(cli, "build_generator", broken_build)

    exit_code = cli.main(["Zeige RAM"])

    captured = capsys.readouterr()
    assert exit_code == cli.EXIT_CONFIG
    assert captured.out == ""
    assert "Konfigurationsfehler" in captured.err


def test_interactive_mode_prints_commands_and_exits_on_eof(
    capsys, monkeypatch
):
    monkeypatch.setattr(cli, "_load_history", lambda: None)
    monkeypatch.setattr(cli, "_save_history", lambda: None)

    answers = iter(["Zeige RAM-Belegung", ""])

    def fake_input(_prompt=""):
        try:
            return next(answers)
        except StopIteration:
            raise EOFError

    monkeypatch.setattr(builtins, "input", fake_input)

    generator = FakeGenerator(result=CommandResult("command", "free -h"))

    exit_code = cli.main([], generator=generator)

    captured = capsys.readouterr()
    assert exit_code == cli.EXIT_OK
    assert "free -h" in captured.out
    assert generator.prompts == ["Zeige RAM-Belegung"]
    # Der Befehl steht als vollständige, eigene Zeile im stdout.
    assert "\nfree -h\n" in captured.out or captured.out.startswith(
        "free -h\n"
    )


def test_interactive_mode_ignores_blank_lines(monkeypatch, capsys):
    monkeypatch.setattr(cli, "_load_history", lambda: None)
    monkeypatch.setattr(cli, "_save_history", lambda: None)

    def fake_input(_prompt=""):
        raise EOFError

    monkeypatch.setattr(builtins, "input", fake_input)

    generator = FakeGenerator(result=CommandResult("command", "free -h"))

    exit_code = cli.main([], generator=generator)

    assert exit_code == cli.EXIT_OK
    assert generator.prompts == []


def test_interactive_mode_continues_after_error(monkeypatch, capsys):
    monkeypatch.setattr(cli, "_load_history", lambda: None)
    monkeypatch.setattr(cli, "_save_history", lambda: None)

    answers = iter(["Erste Anfrage", "Zweite Anfrage"])

    def fake_input(_prompt=""):
        try:
            return next(answers)
        except StopIteration:
            raise EOFError

    monkeypatch.setattr(builtins, "input", fake_input)

    generator = FakeGenerator(error=ProviderError("Temporary failure"))

    exit_code = cli.main([], generator=generator)

    captured = capsys.readouterr()
    assert exit_code == cli.EXIT_OK
    assert generator.prompts == ["Erste Anfrage", "Zweite Anfrage"]
    assert "Temporary failure" in captured.err
    # Fehler erzeugen keine Befehlsausgabe; übrig bleibt nur der
    # Readline-Prompt und die abschließende Leerzeile.
    assert captured.out.replace(cli.PROMPT, "").strip() == ""


def test_interactive_mode_keyboard_interrupt_returns_130(monkeypatch):
    monkeypatch.setattr(cli, "_load_history", lambda: None)
    monkeypatch.setattr(cli, "_save_history", lambda: None)

    def fake_input(_prompt=""):
        raise KeyboardInterrupt

    monkeypatch.setattr(builtins, "input", fake_input)

    exit_code = cli.main([], generator=FakeGenerator())

    assert exit_code == cli.EXIT_INTERRUPTED


def test_interactive_mode_never_executes_generated_commands(monkeypatch):
    # Regressionsschutz: Die CLI darf den generierten Befehl unter keinen
    # Umständen selbst ausführen (Produktdefinition, Abschnitt 1).
    monkeypatch.setattr(cli, "_load_history", lambda: None)
    monkeypatch.setattr(cli, "_save_history", lambda: None)

    def fake_input(_prompt=""):
        raise EOFError

    monkeypatch.setattr(builtins, "input", fake_input)

    import leanux.cli as cli_module

    forbidden = ["system", "popen", "spawn", "run", "check_output"]
    for name in forbidden:
        assert not hasattr(cli_module, name), (
            f"cli.py darf keine Ausführungsfunktion '{name}' besitzen"
        )


def test_history_roundtrip(tmp_path, monkeypatch):
    history_path = tmp_path / "history"
    monkeypatch.setattr(cli, "HISTORY_PATH", history_path)

    import readline

    readline.clear_history()
    readline.add_history("Zeige RAM-Belegung")
    cli._save_history(history_path)

    assert history_path.is_file()

    readline.clear_history()
    cli._load_history(history_path)

    assert readline.get_history_item(1) == "Zeige RAM-Belegung"

    readline.clear_history()


def test_history_save_creates_missing_directory(tmp_path, monkeypatch):
    history_path = tmp_path / "cache" / "leanux" / "history"
    monkeypatch.setattr(cli, "HISTORY_PATH", history_path)

    import readline

    readline.clear_history()
    readline.add_history("Suche Logdateien")

    cli._save_history(history_path)

    assert history_path.is_file()

    readline.clear_history()


def test_oneshot_help_shows_exit_codes(capsys):
    with pytest.raises(SystemExit) as excinfo:
        cli.main(["--help"])

    assert excinfo.value.code == 0

    captured = capsys.readouterr()
    assert "Exit-Codes" in captured.out


def test_oneshot_keyboard_interrupt_returns_130_without_traceback(capsys):
    generator = FakeGenerator(error=KeyboardInterrupt())

    exit_code = cli.main(["Zeige RAM"], generator=generator)

    captured = capsys.readouterr()
    assert exit_code == cli.EXIT_INTERRUPTED
    assert captured.out == ""
    assert "Abgebrochen" in captured.err
    assert "Traceback" not in captured.err


def test_bash_integration_path_prints_existing_loader_path(capsys):
    exit_code = cli.main(["--bash-integration-path"])

    captured = capsys.readouterr()
    assert exit_code == cli.EXIT_OK
    output_path = captured.out.strip()
    assert output_path.endswith("leanux.bash")
    assert Path(output_path).is_file()


def test_install_and_uninstall_flags_roundtrip(capsys, tmp_path):
    bashrc_path = tmp_path / ".bashrc"
    bashrc_path.write_text("alias keep='me'\n", encoding="utf-8")
    home = tmp_path / "share"

    exit_code = cli.main(
        ["--install-bashrc", "--bashrc", str(bashrc_path), "--bash-home", str(home)]
    )
    captured = capsys.readouterr()
    assert exit_code == cli.EXIT_OK
    assert "installiert" in captured.out
    content = bashrc_path.read_text(encoding="utf-8")
    assert "alias keep='me'\n" in content
    assert bashrc.MARKER_BEGIN in content

    exit_code = cli.main(
        ["--uninstall-bashrc", "--bashrc", str(bashrc_path), "--bash-home", str(home)]
    )
    captured = capsys.readouterr()
    assert exit_code == cli.EXIT_OK
    assert "entfernt" in captured.out
    content = bashrc_path.read_text(encoding="utf-8")
    assert bashrc.MARKER_BEGIN not in content
    assert "alias keep='me'\n" in content
    assert not (home / "leanux.bash").exists()


def test_install_flag_works_without_configuration(capsys, tmp_path):
    # Verwaltungs-Flags dürfen keine config.toml benötigen.
    exit_code = cli.main(
        ["--install-bashrc", "--bashrc", str(tmp_path / ".bashrc"),
         "--bash-home", str(tmp_path / "share")]
    )

    assert exit_code == cli.EXIT_OK
    assert (tmp_path / ".bashrc").is_file()


def test_bash_flags_are_mutually_exclusive(capsys):
    with pytest.raises(SystemExit) as excinfo:
        cli.main(["--install-bashrc", "--uninstall-bashrc"])

    assert excinfo.value.code == 2


def test_uninstall_discovers_custom_loader_path_without_bash_home(capsys, tmp_path):
    bashrc_path = tmp_path / ".bashrc"
    custom_home = tmp_path / "custom-loader"
    cli.main(["--install-bashrc", "--bashrc", str(bashrc_path), "--bash-home", str(custom_home)])

    exit_code = cli.main(["--uninstall-bashrc", "--bashrc", str(bashrc_path)])

    assert exit_code == cli.EXIT_OK
    assert not (custom_home / "leanux.bash").exists()


def test_console_entry_points_are_terminal_first():
    import tomllib

    project = tomllib.loads(Path(__file__).resolve().parents[1].joinpath("pyproject.toml").read_text())
    assert project["project"]["scripts"]["leanux"] == "leanux.cli:main"
    assert project["project"]["scripts"]["leanux-gui"] == "leanux.app:main"


def test_history_permissions_are_private_with_open_umask(tmp_path):
    import os
    import readline
    import stat

    path = tmp_path / 'private' / 'history'
    previous = os.umask(0)
    try:
        readline.clear_history()
        readline.add_history('test data')
        cli._save_history(path)
    finally:
        os.umask(previous)
        readline.clear_history()
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_history_refuses_symlink_and_preserves_target(tmp_path):
    import readline

    victim = tmp_path / 'victim'
    victim.write_text('foreign')
    path = tmp_path / 'history'
    path.symlink_to(victim)
    readline.clear_history()
    readline.add_history('test data')
    cli._save_history(path)
    readline.clear_history()
    assert victim.read_text() == 'foreign'
    assert path.is_symlink()


def test_existing_history_permissions_are_restricted(tmp_path):
    import stat

    path = tmp_path / 'history'
    path.write_text('test data\n')
    path.chmod(0o644)
    cli._load_history(path)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
