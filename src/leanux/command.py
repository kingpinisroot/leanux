from dataclasses import dataclass
import re
import posixpath
import os
import shlex

from leanux.errors import CommandValidationError


@dataclass(frozen=True)
class CommandResult:
    kind: str
    content: str


BLOCKED_COMMANDS = {
    "mkfs", "fdisk", "parted", "wipefs", "shred",
    "shutdown", "reboot", "poweroff", "halt",
}

BLOCKED_SHELLS = {
    "sh", "bash", "dash", "zsh", "fish",
    "ksh", "csh", "tcsh",
}

BLOCKED_OPERATORS = (";", "&&", "||", "`", "$(")
BLOCKED_EXECUTABLES = {"xargs"}
CODE_EXECUTORS = {"python", "python2", "python3", "perl", "awk", "gawk", "mawk", "php", "ruby", "node"}
PROCESS_SUBSTITUTION_RE = re.compile(r"(?:<|>)\s*\(")
DECLINED_RE = re.compile(r"^declined\s*:(?:\s*(\S.*?))?\s*$", re.IGNORECASE)

VALID_KINDS = ("command", "clarification", "declined")

SUDO_OPTIONS_WITH_ARGUMENTS = {
    "-u", "--user",
    "-g", "--group",
    "-h", "--host",
    "-p", "--prompt",
    "-C", "--close-from",
    "-T", "--command-timeout",
}

GLOBAL_SEARCH_INTENT = re.compile(
    r"\b(systemweit|gesamte[nmrs]?\s+system|"
    r"gesamte[nmrs]?\s+dateisystem|root-verzeichnis|"
    r"gesamte[nmrs]?\s+festplatte|überall|im ganzen system)\b",
    re.IGNORECASE,
)


def _is_global_find(tokens: list[str]) -> bool:
    if not tokens or tokens[0] != "find":
        return False
    index = 1
    while index < len(tokens) and tokens[index] in {"-H", "-L", "-P"}:
        index += 1
    for token in tokens[index:]:
        if token.startswith("-") or token in {"!", "("}:
            break
        if (posixpath.normpath(token) in {"/", "//", "/*", "//*"}
                or os.path.realpath(token) in {"/", "//"}):
            return True
    return False


def _get_executable(tokens: list[str]) -> tuple[str, list[str]]:
    index = 0

    while index < len(tokens):
        if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", tokens[index]):
            index += 1
            continue
        if any(char in tokens[index] for char in "$`*?[]{}~\\"):
            raise CommandValidationError("Dynamic executable is not supported.")
        executable = tokens[index].rsplit("/", 1)[-1]

        if executable in {"sudo", "doas"}:
            index += 1

            while index < len(tokens):
                option = tokens[index]

                if option == "--":
                    index += 1
                    break

                if option in SUDO_OPTIONS_WITH_ARGUMENTS:
                    index += 2
                    continue

                if any(
                    option.startswith(long_option + "=")
                    for long_option in (
                        "--user", "--group", "--host", "--prompt",
                        "--close-from", "--command-timeout",
                    )
                ):
                    index += 1
                    continue

                if option.startswith("-") and not option.startswith("--"):
                    if any(flag in option[1:] for flag in "si"):
                        raise CommandValidationError("Privilege wrapper shell mode is not supported.")
                    index += 1
                    continue

                if option.startswith("-"):
                    raise CommandValidationError("Unsupported privilege wrapper option.")
                break

            continue

        if executable in {"command", "exec"}:
            index += 1
            if executable == "command" and index < len(tokens) and tokens[index] == "-p":
                index += 1
            if index < len(tokens) and tokens[index] == "--":
                index += 1
            elif index < len(tokens) and tokens[index].startswith("-"):
                raise CommandValidationError("Unsupported command wrapper option.")
            continue

        if executable == "env":
            index += 1

            while index < len(tokens):
                token = tokens[index]

                if token == "--":
                    index += 1
                    break
                if token in {"-i", "--ignore-environment"}:
                    index += 1
                elif token in {"-u", "--unset"}:
                    index += 2
                elif token.startswith("--unset="):
                    index += 1
                elif token in {"-S", "--split-string"} or token.startswith(("-S", "--split-string=")):
                    raise CommandValidationError("env split-string is not supported.")
                elif token.startswith("-"):
                    raise CommandValidationError("Unsupported env option.")
                elif "=" in token and not token.startswith("="):
                    index += 1
                else:
                    break

            continue

        break

    if index >= len(tokens):
        return "", []

    return tokens[index].rsplit("/", 1)[-1], tokens[index:]


def _is_destructive(tokens: list[str]) -> str | None:
    executable, command_tokens = _get_executable(tokens)

    if not executable:
        raise CommandValidationError("No executable found.")

    if executable in {"busybox", "nice", "timeout", "nohup", "setsid", "stdbuf", "chroot", "ionice", "chrt", "systemd-run", "parallel", "strace"}:
        return f"unsupported command wrapper: {executable}"

    if executable == "tee":
        after_separator = False
        for token in command_tokens[1:]:
            if token == "--" and not after_separator:
                after_separator = True
            elif after_separator or token == "-" or not token.startswith("-"):
                _check_write_target(token)

    if executable in BLOCKED_SHELLS:
        return f"shell interpreter: {executable}"

    if executable in BLOCKED_COMMANDS or executable.startswith("mkfs."):
        return executable

    if executable == "eval" or executable in BLOCKED_EXECUTABLES:
        return executable

    if executable in CODE_EXECUTORS and (
        any(
            token in {"-c", "-e", "--eval", "--execute"}
            or token.startswith(("-c", "-e")) and len(token) > 2
            for token in command_tokens[1:]
        )
        or (executable in {"awk", "gawk", "mawk"} and re.search(r"\bsystem\s*\(", " ".join(command_tokens)))
    ):
        return f"inline code execution: {executable}"

    if executable == "sed" and any(
        token == "-i" or (token.startswith("-") and "i" in token[1:] and not token.startswith("--"))
        for token in command_tokens[1:]
    ):
        return "sed in-place editing"

    if executable == "find" and any(
        token in {"-exec", "-execdir", "-ok", "-okdir"}
        for token in command_tokens[1:]
    ):
        return "find command execution (-exec/-ok)"

    if executable == "rm":
        options = [
            token for token in command_tokens[1:]
            if token.startswith("-") and token != "--"
        ]
        targets = []
        after_separator = False

        for token in command_tokens[1:]:
            if token == "--":
                after_separator = True
                continue
            if after_separator or not token.startswith("-"):
                targets.append(token)

        recursive = any(
            token in {"-r", "-R", "--recursive"}
            or (token.startswith("--") and len(token) > 2 and "--recursive".startswith(token))
            or (
                token.startswith("-")
                and not token.startswith("--")
                and any(flag in token[1:] for flag in "rR")
            )
            for token in options
        )

        dangerous_targets = {"/", "/*", "//", "~", "~/", "~/*", "$HOME", "${HOME}", "$HOME/", "${HOME}/", "$HOME/*", "${HOME}/*"}
        if recursive and any(
            any(char in target for char in "$`*?[]{}~\\")
            or posixpath.normpath(target) in {"/", "//"}
            or os.path.realpath(target) in {"/", "//", "/home", "/root", os.path.expanduser("~")}
            or os.path.realpath(target).startswith(("/home/", "/root/", os.path.expanduser("~") + "/"))
            or target in dangerous_targets
            or target.startswith(("$HOME/", "${HOME}/"))
            for target in targets
        ):
            return "rm"

    if executable == "find" and "-delete" in command_tokens:
        return "find -delete"

    if executable == "dd" and any(
        token.startswith("of=/dev/")
        for token in command_tokens[1:]
    ):
        return "dd writing to a device"

    return None


def _check_write_target(target: str) -> None:
    if target == "/dev/null":
        return
    if not target or any(char in target for char in "$`*?[]{}~\\"):
        raise CommandValidationError("Dynamic write target is not supported.")
    if not posixpath.isabs(target):
        raise CommandValidationError("Unsafe or relative write target is not supported.")
    normalized = os.path.realpath(posixpath.normpath(target))
    if not normalized.startswith("/") or normalized.startswith(("/etc/", "/boot/", "/usr/", "/var/lib/", "/root/", "/home/", "/dev/", "/proc/", "/sys/")) or normalized in {"/", "/etc", "/boot", "/usr", "/var/lib", "/root", "/home", "/dev", "/proc", "/sys"}:
        raise CommandValidationError("Unsafe or relative write target is not supported.")


def _shell_parts(content: str) -> list[list[str]]:
    # Recognize operators only outside quotes, retaining words for shlex.
    pieces: list[tuple[str, str]] = []
    chunk = ""
    quote = None
    escaped = False
    index = 0
    while index < len(content):
        char = content[index]
        if escaped:
            chunk += char
            escaped = False
        elif char == "\\" and quote != "'":
            chunk += char
            escaped = True
        elif quote:
            chunk += char
            if char == quote:
                quote = None
        elif char in "\"'":
            quote = char
            chunk += char
        elif char in "(){}":
            raise CommandValidationError("Unsupported shell grouping or expansion.")
        elif char in "|<>&":
            if char == "&":
                raise CommandValidationError("Unsupported shell operator.")
            if chunk and chunk[-1].isdigit() and (len(chunk) == 1 or chunk[-2].isspace()):
                chunk = chunk[:-1]
            pieces.extend(("word", word) for word in shlex.split(chunk))
            chunk = ""
            operator = char
            if index + 1 < len(content) and content[index + 1] == char:
                operator += char
                index += 1
            pieces.append(("operator", operator))
        else:
            chunk += char
        index += 1
    pieces.extend(("word", word) for word in shlex.split(chunk))
    segments: list[list[str]] = [[]]
    index = 0
    while index < len(pieces):
        kind, value = pieces[index]
        if kind == "word":
            segments[-1].append(value)
        elif value == "|":
            if not segments[-1]:
                raise CommandValidationError("Invalid empty pipeline segment.")
            segments.append([])
        elif value in {">", ">>"}:
            index += 1
            if index >= len(pieces) or pieces[index][0] != "word":
                raise CommandValidationError("Missing redirection target.")
            _check_write_target(pieces[index][1])
        elif value == "<":
            index += 1
            if index >= len(pieces) or pieces[index][0] != "word":
                raise CommandValidationError("Missing redirection target.")
        else:
            raise CommandValidationError("Unsupported shell operator.")
        index += 1
    if not segments[-1]:
        raise CommandValidationError("Invalid empty pipeline segment.")
    return segments


def validate_response(
    response: str,
    prompt: str | None = None,
) -> CommandResult:
    if not isinstance(response, str):
        raise CommandValidationError("Response must be text.")

    content = response.strip()

    if not content:
        raise CommandValidationError("Response is empty.")

    if len(content) > 4096:
        raise CommandValidationError("Response exceeds maximum length.")

    invalid_controls = [
        (index, ord(char), repr(char))
        for index, char in enumerate(content)
        if ord(char) < 32 and char not in "\t"
    ]

    if invalid_controls:
        details = ", ".join(
            f"position {index}: {representation} (U+{code:04X})"
            for index, code, representation in invalid_controls[:5]
        )
        raise CommandValidationError(
            f"Provider response contains invalid control characters: {details}"
        )

    if "\n" in content or "\r" in content:
        raise CommandValidationError("Only one line is allowed.")

    if content.startswith("```") or content.endswith("```"):
        raise CommandValidationError("Markdown code fences are not allowed.")

    if PROCESS_SUBSTITUTION_RE.search(content):
        raise CommandValidationError("Process substitution is not allowed.")

    declined_match = DECLINED_RE.match(content)

    if declined_match:
        reason = (declined_match.group(1) or "").strip()

        if reason.endswith("?"):
            # Der Typ ist durch das Präfix eindeutig; eine als Frage
            # formulierte Begründung ist kein Grund zur Ablehnung.
            reason = reason.rstrip("?").rstrip()

        if not reason:
            raise CommandValidationError(
                "Declined response is missing a reason."
            )

        return CommandResult(kind="declined", content=reason)

    explicit_command = content.startswith("COMMAND:")
    if explicit_command:
        content = content[len("COMMAND:"):].strip()
        if not content:
            raise CommandValidationError("Command response is empty.")
    if content.endswith("?") and not explicit_command:
        return CommandResult(kind="clarification", content=content)

    if any(operator in content for operator in BLOCKED_OPERATORS):
        raise CommandValidationError(
            "Command chaining or nested shell execution is not allowed."
        )

    try:
        segments = _shell_parts(content)
    except ValueError as exc:
        raise CommandValidationError("Invalid shell syntax.") from exc

    for segment in segments:
        destructive = _is_destructive(segment)

        if destructive:
            raise CommandValidationError(
                f"Potentially destructive command blocked: {destructive}"
            )

    if not GLOBAL_SEARCH_INTENT.search(prompt or "") and any(
        _is_global_find(_get_executable(segment)[1]) for segment in segments
    ):
        return CommandResult(
            kind="clarification",
            content="Welches Verzeichnis soll durchsucht werden?",
        )

    return CommandResult(kind="command", content=content)
