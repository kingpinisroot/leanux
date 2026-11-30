import pytest

from leanux.command import validate_response
from leanux.errors import CommandValidationError


def test_valid_command():
    result = validate_response("grep -Rni 'version' .")

    assert result.kind == "command"
    assert result.content == "grep -Rni 'version' ."


def test_valid_pipeline():
    result = validate_response("grep version file.txt | sort")

    assert result.kind == "command"


def test_clarification():
    result = validate_response("In welchem Verzeichnis soll ich suchen?")

    assert result.kind == "clarification"


@pytest.mark.parametrize(
    "response",
    [
        "",
        "   ",
        "echo hello\necho world",
        "echo hello; echo world",
        "echo hello && rm -rf /",
        "echo hello || echo world",
        "echo $(whoami)",
        "echo `whoami`",
        "```bash\necho hello\n```",
    ],
)
def test_reject_invalid_response(response):
    with pytest.raises(CommandValidationError):
        validate_response(response)


def test_reject_non_string():
    with pytest.raises(CommandValidationError):
        validate_response(None)


def test_reject_oversized_response():
    with pytest.raises(CommandValidationError):
        validate_response("echo " + "x" * 5000)


def test_reject_unclosed_quotes():
    with pytest.raises(CommandValidationError):
        validate_response("echo 'unfinished")


def test_global_find_without_scope_returns_clarification():
    result = validate_response(
        'find / -type f -name "*.log" -size +10M',
        prompt="Finde alle Logdateien über 10 MB.",
    )

    assert result.kind == "clarification"
    assert "Welches Verzeichnis" in result.content


def test_global_find_with_explicit_system_scope_is_allowed():
    result = validate_response(
        'find / -type f -name "*.log"',
        prompt="Durchsuche das gesamte Dateisystem nach Logdateien.",
    )

    assert result.kind == "command"


def test_destructive_format_command_is_blocked():
    with pytest.raises(CommandValidationError):
        validate_response("mkfs.ext4 /dev/sda1")


def test_dynamic_shell_execution_is_blocked():
    with pytest.raises(CommandValidationError):
        validate_response("eval 'rm -rf /'")


def test_safe_pipeline_is_allowed():
    result = validate_response(
        'ps aux | grep "[p]ython"'
    )

    assert result.kind == "command"


@pytest.mark.parametrize(
    "response",
    [
        "sudo mkfs.ext4 /dev/sda1",
        "sudo reboot",
        "rm -rf /",
        "sudo rm -rf /",
        "find / -type f -delete",
        "sudo find / -delete",
        "dd if=/dev/zero of=/dev/sda",
        "sudo dd if=/dev/zero of=/dev/sda",
    ],
)
def test_reject_destructive_commands(response):
    with pytest.raises(CommandValidationError):
        validate_response(response)


@pytest.mark.parametrize(
    "response",
    [
        "echo hello |",
        "| grep hello",
        "echo hello || grep hello",
        "echo hello && grep hello",
    ],
)
def test_reject_invalid_or_chained_shell_operators(response):
    with pytest.raises(CommandValidationError):
        validate_response(response)


@pytest.mark.parametrize(
    "response",
    [
        "sudo --user root mkfs.ext4 /dev/sda1",
        "sudo --group root reboot",
        "env MODE=test sudo --user root shutdown now",
        "bash -c 'rm -rf /'",
        "sh -c 'mkfs.ext4 /dev/sda1'",
        "/bin/bash -c 'reboot'",
        "dash -c 'rm -rf /'",
    ],
)
def test_reject_shell_and_privilege_bypass(response):
    with pytest.raises(CommandValidationError):
        validate_response(response)
