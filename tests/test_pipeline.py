from leanux.generator import CommandGenerator
from leanux.command import CommandResult


class FakeProvider:
    def __init__(self, response):
        self.response = response
        self.received_prompt = None

    def generate(self, prompt):
        self.received_prompt = prompt
        return self.response


def test_pipeline_returns_validated_command():
    provider = FakeProvider("free -h")
    generator = CommandGenerator(provider)

    result = generator.generate("Zeige mir die RAM-Auslastung")

    assert isinstance(result, CommandResult)
    assert result.kind == "command"
    assert result.content == "free -h"
    assert provider.received_prompt == "Zeige mir die RAM-Auslastung"


def test_pipeline_returns_clarification():
    provider = FakeProvider("Welches Verzeichnis soll durchsucht werden?")
    generator = CommandGenerator(provider)

    result = generator.generate("Suche nach großen Logdateien")

    assert result.kind == "clarification"
    assert (
        result.content == "Welches Verzeichnis soll durchsucht werden?"
    )


def test_pipeline_rejects_dangerous_command():
    provider = FakeProvider("mkfs.ext4 /dev/sda")
    generator = CommandGenerator(provider)

    from leanux.errors import CommandValidationError

    try:
        generator.generate("Formatiere die Festplatte")
    except CommandValidationError:
        pass
    else:
        raise AssertionError("Dangerous command was not rejected")


def test_pipeline_preserves_explicit_global_search_intent():
    provider = FakeProvider('find / -type f -name "*.log"')
    generator = CommandGenerator(provider)

    result = generator.generate("Suche systemweit nach Logdateien")

    assert result.kind == "command"
    assert result.content == 'find / -type f -name "*.log"'
