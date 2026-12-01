import pytest

from leanux.generator import CommandGenerator
from leanux.command import CommandResult
from leanux.errors import ProviderError, CommandValidationError


class MockProvider:
    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error
        self.last_prompt = None

    def generate(self, prompt):
        self.last_prompt = prompt

        if self.error:
            raise self.error

        return self.response


def test_generate_command():
    provider = MockProvider("grep -Rni 'version' .")
    generator = CommandGenerator(provider)

    result = generator.generate("  Find the version  ")

    assert result == CommandResult(
        kind="command",
        content="grep -Rni 'version' .",
    )
    assert provider.last_prompt == "Find the version"


def test_generate_returns_clarification():
    generator = CommandGenerator(
        MockProvider("Which directory should I search?")
    )

    result = generator.generate("Find something")

    assert result == CommandResult(
        kind="clarification",
        content="Which directory should I search?",
    )


def test_generate_returns_declined():
    generator = CommandGenerator(
        MockProvider("DECLINED: Formatting a disk is destructive.")
    )

    result = generator.generate("Format the disk")

    assert result == CommandResult(
        kind="declined",
        content="Formatting a disk is destructive.",
    )


def test_provider_error_propagates():
    error = ProviderError("Connection failed")
    generator = CommandGenerator(MockProvider(error=error))

    with pytest.raises(ProviderError):
        generator.generate("Find a file")


def test_invalid_response_rejected():
    generator = CommandGenerator(
        MockProvider("echo hello; rm -rf /")
    )

    with pytest.raises(CommandValidationError):
        generator.generate("Do something")


@pytest.mark.parametrize("prompt", ["", "   ", None])
def test_empty_prompt_rejected(prompt):
    generator = CommandGenerator(MockProvider("echo hello"))

    with pytest.raises(ValueError):
        generator.generate(prompt)
