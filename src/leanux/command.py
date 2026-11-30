from dataclasses import dataclass
import re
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
    return (
        len(tokens) > 1
        and tokens[0] == "find"
        and tokens[1] in {"/", "/*"}
    )


def _split_pipeline(tokens: list[str]) -> list[list[str]]:
    segments = []
    current = []

    for token in tokens:
        if token == "|":
            if not current:
                raise CommandValidationError("Invalid empty pipeline segment.")
            segments.append(current)
            current = []
        else:
            current.append(token)

    if not current:
        raise CommandValidationError("Pipeline cannot end with an empty segment.")

    segments.append(current)
    return segments


def _get_executable(tokens: list[str]) -> tuple[str, list[str]]:
    index = 0

    while index < len(tokens):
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
                    index += 1
                    continue

                break

            continue

        if executable in {"command", "exec"}:
            index += 1
            continue

        if executable == "env":
            index += 1

            while index < len(tokens):
                token = tokens[index]

                if token in {"-i", "--ignore-environment"}:
                    index += 1
                elif token in {"-u", "--unset"}:
                    index += 2
                elif token.startswith("--unset="):
                    index += 1
                elif token.startswith("-"):
                    index += 1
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

    if executable in BLOCKED_SHELLS:
        return f"shell interpreter: {executable}"

    if executable in BLOCKED_COMMANDS or executable.startswith("mkfs."):
        return executable

    if executable == "eval":
        return executable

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
            or (
                token.startswith("-")
                and not token.startswith("--")
                and "r" in token[1:]
            )
            for token in options
        )

        if recursive and any(target in {"/", "/*", "//"} for target in targets):
            return "rm"

    if executable == "find" and "-delete" in command_tokens:
        return "find -delete"

    if executable == "dd" and any(
        token.startswith("of=/dev/")
        for token in command_tokens[1:]
    ):
        return "dd writing to a device"

    return None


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

    if any(ord(char) < 32 and char not in "\t" for char in content):
        raise CommandValidationError("Control characters are not allowed.")

    if "\n" in content or "\r" in content:
        raise CommandValidationError("Only one line is allowed.")

    if content.startswith("```") or content.endswith("```"):
        raise CommandValidationError("Markdown code fences are not allowed.")

    if content.endswith("?") and not re.search(r"[|;&<>`$]", content):
        return CommandResult(kind="clarification", content=content)

    if any(operator in content for operator in BLOCKED_OPERATORS):
        raise CommandValidationError(
            "Command chaining or nested shell execution is not allowed."
        )

    try:
        tokens = shlex.split(content, posix=True)
    except ValueError as exc:
        raise CommandValidationError("Invalid shell syntax.") from exc

    if not tokens:
        raise CommandValidationError("No command found.")

    segments = _split_pipeline(tokens)

    for segment in segments:
        destructive = _is_destructive(segment)

        if destructive:
            raise CommandValidationError(
                f"Potentially destructive command blocked: {destructive}"
            )

    first_executable, first_command = _get_executable(segments[0])

    if (
        first_executable == "find"
        and _is_global_find(first_command)
        and not GLOBAL_SEARCH_INTENT.search(prompt or "")
    ):
        return CommandResult(
            kind="clarification",
            content="Welches Verzeichnis soll durchsucht werden?",
        )

    return CommandResult(kind="command", content=content)
