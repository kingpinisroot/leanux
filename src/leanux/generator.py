from leanux.command import CommandResult, validate_response


class CommandGenerator:
    def __init__(self, provider):
        self.provider = provider

    def generate(self, prompt: str) -> CommandResult:
        if not isinstance(prompt, str) or not prompt.strip():
            raise ValueError("Prompt must not be empty.")

        clean_prompt = prompt.strip()

        return validate_response(
            self.provider.generate(clean_prompt),
            prompt=clean_prompt,
        )
