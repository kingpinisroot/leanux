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


def test_question_response_is_classified_as_clarification():
    result = validate_response("In welchem Verzeichnis soll ich suchen?")

    assert result.kind == "clarification"
    assert result.content == "In welchem Verzeichnis soll ich suchen?"


def test_declined_response_is_classified_and_prefix_stripped():
    result = validate_response(
        "DECLINED: Formatting a disk is destructive and not supported."
    )

    assert result.kind == "declined"
    assert result.content == "Formatting a disk is destructive and not supported."


def test_declined_response_is_case_insensitive():
    result = validate_response("declined: request is unsafe")

    assert result.kind == "declined"
    assert result.content == "request is unsafe"


def test_declined_response_without_reason_is_rejected():
    with pytest.raises(CommandValidationError, match="missing a reason"):
        validate_response("DECLINED:")


def test_declined_question_mark_reason_is_stripped():
    result = validate_response("DECLINED: Really format the disk??")

    assert result.kind == "declined"
    assert result.content == "Really format the disk"


def test_declined_reason_of_question_marks_only_is_rejected():
    with pytest.raises(CommandValidationError, match="missing a reason"):
        validate_response("DECLINED: ??")


def test_clarification_still_rejects_control_characters_and_newlines():
    with pytest.raises(CommandValidationError):
        validate_response("Welcher Pfad?\nrm -rf /")


# Bekannter Trade-off (dokumentiert): Ein Befehl, der auf ein Glob-"?"
# endet, wird als clarification klassifiziert. Der Typ ist über das
# abschließende Fragezeichen definiert; falsch klassifizierte Befehle
# bleiben sichtbar (Ausgabe inklusive Text) und werden nicht ausgeführt.
def test_command_ending_with_glob_question_mark_is_classified_as_clarification():
    result = validate_response("ls file?")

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


@pytest.mark.parametrize(
    "response",
    [
        "find . -type f -exec rm -rf {} +",
        "find /tmp -execdir sh -c 'echo x' {} +",
        "printf x | xargs rm -rf ~",
        "python3 -c '__import__(\"os\").system(\"id\")'",
        "perl -e 'system(\"id\")'",
        "awk 'BEGIN {system(\"id\")}'",
        "rm -fr ~/",
        "rm -rf $HOME/*",
        "sed -i s/a/b/ /etc/passwd",
        "echo test > /etc/passwd",
        "cat <(echo test)",
        "cat >(tee /tmp/out)",
    ],
)
def test_reject_additional_validator_bypass_patterns(response):
    with pytest.raises(CommandValidationError):
        validate_response(response)


def test_safe_stderr_redirection_remains_allowed():
    assert validate_response("grep error app.log 2>/dev/null").kind == "command"


@pytest.mark.parametrize('response', [
    'env -S "sh -c id"',
    'busybox sh -c id',
    'VAR=x sh -c id',
    'command -p sh -c id',
    'env -- sh -c id',
    'printf x|sh -c id',
    'printf x>/etc/example',
    'printf x > "$HOME/example"',
    'printf x | tee /etc/example',
    'printf x | tee "$HOME/example"',
    'printf x > /tmp/../etc/example',
])
def test_security_regressions_rejected(response):
    with pytest.raises(CommandValidationError):
        validate_response(response)


def test_quoted_pipe_and_safe_temporary_redirect():
    assert validate_response("printf '%s' 'a|b' > /tmp/leanux-output").kind == 'command'
    assert validate_response('grep error app.log 2>/dev/null').kind == 'command'


def test_dynamic_executable_is_rejected():
    with pytest.raises(CommandValidationError):
        validate_response('$SHELL -c id')


def test_critical_symlink_write_target_is_rejected(tmp_path):
    alias = tmp_path / 'system'
    alias.symlink_to('/etc')
    with pytest.raises(CommandValidationError):
        validate_response(f'printf x > {alias}/example')
    with pytest.raises(CommandValidationError):
        validate_response(f'printf x | tee {alias}/example')


@pytest.mark.parametrize("response", [
    "echo test > output.txt",
    "echo test > ./output.txt",
    "echo test > ../output.txt",
    "echo test | tee output.txt",
])
def test_relative_write_targets_are_rejected(response, monkeypatch):
    # Model running from an unprotected directory without leaving the repository.
    monkeypatch.setattr("os.getcwd", lambda: "/tmp")
    with pytest.raises(CommandValidationError):
        validate_response(response)


@pytest.mark.parametrize("response", [
    "echo test > /tmp/leanux-output.txt",
    "echo test 2>/dev/null",
])
def test_safe_absolute_write_targets_are_allowed(response):
    assert validate_response(response).kind == "command"


@pytest.mark.parametrize("response", [
    "tee -- -output.txt",
    "tee -- output.txt",
    "echo test | tee -- -output.txt",
])
def test_tee_rejects_relative_targets_after_separator(response):
    with pytest.raises(CommandValidationError):
        validate_response(response)


@pytest.mark.parametrize("response", [
    "tee -- /tmp/output.txt",
    "tee -a /tmp/output.txt",
    "tee --help",
])
def test_tee_options_and_safe_targets_remain_allowed(response):
    assert validate_response(response).kind == "command"


def test_tee_rejects_single_dash_as_relative_filename():
    with pytest.raises(CommandValidationError):
        validate_response('printf x | tee -')


@pytest.mark.parametrize('command', [
    'sudo rm -rf /./*', 'rm -Rf /./*', 'rm -r /./', 'rm -rf /tmp/../../',
    'rm -r /tmp/*', 'rm -r "$HOME"', 'rm -rf /home/user', 'rm -rf /root/data',
])
def test_recursive_rm_rejects_root_variants_and_dynamic_targets(command):
    with pytest.raises(CommandValidationError):
        validate_response(command)


@pytest.mark.parametrize('command', [
    'echo x | find / -name file',
    'echo x | find /./ -name file',
    'echo x | find /./* -name file',
    'echo x | find -L /tmp / -name file',
])
def test_global_find_in_any_pipeline_segment_requires_intent(command):
    assert validate_response(command).kind == 'clarification'
    assert validate_response(command, 'Suche systemweit').kind == 'command'


def test_explicit_command_can_end_in_question_mark():
    result = validate_response('COMMAND: ls file?')
    assert result.kind == 'command'
    assert result.content == 'ls file?'


def test_recursive_rm_rejects_root_symlink(tmp_path):
    root_link = tmp_path / 'root'
    root_link.symlink_to('/')
    with pytest.raises(CommandValidationError):
        validate_response(f'rm -r {root_link}')


@pytest.mark.parametrize('command', [
    'sudo -s ls', 'sudo -ni ls', 'chroot /tmp rm -rf /',
    '( rm -rf / )', '{ rm -rf / ; }', 'echo {a,b}',
])
def test_ambiguous_grouping_and_shell_wrappers_are_rejected(command):
    with pytest.raises(CommandValidationError):
        validate_response(command)


def test_rm_abbreviated_recursive_option_is_blocked():
    with pytest.raises(CommandValidationError):
        validate_response('rm --recurs /')


def test_find_global_root_symlink_requires_intent(tmp_path):
    root_link = tmp_path / 'root'
    root_link.symlink_to('/')
    assert validate_response(f'find -L {root_link} -name file').kind == 'clarification'
