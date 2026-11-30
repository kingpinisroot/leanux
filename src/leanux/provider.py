import json
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from leanux.config import ProviderConfig
from leanux.errors import ProviderError


MAX_RESPONSE_BYTES = 1024 * 1024

SYSTEM_PROMPT = """You are Leanux QuickCommand.

Convert the user's request into exactly one Bash command.

Rules:
- Output exactly one Bash command.
- No Markdown, code fences, explanations or alternatives.
- Never execute commands.
- Never claim that a command was executed.
- If the request is ambiguous, ask one short clarification.
- Prefer safe, non-destructive commands.
- Do not invent file paths or system state.
"""


class OpenAICompatibleProvider:
    def __init__(self, config: ProviderConfig):
        self.config = config

    def generate(self, prompt: str) -> str:
        if not isinstance(prompt, str) or not prompt.strip():
            raise ProviderError("Prompt must not be empty.")

        url = f"{self.config.base_url}/chat/completions"

        payload = {
            "model": self.config.model,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": prompt.strip()},
            ],
            "temperature": 0.1,
            "stream": False,
        }

        request = Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {self.config.api_key}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            method="POST",
        )

        try:
            with urlopen(request, timeout=self.config.timeout) as response:
                raw_data = response.read(MAX_RESPONSE_BYTES + 1)

            if len(raw_data) > MAX_RESPONSE_BYTES:
                raise ProviderError("Provider response exceeds the 1 MiB size limit.")

            data = json.loads(raw_data.decode("utf-8"))

        except ProviderError:
            raise
        except HTTPError as exc:
            if exc.code == 429:
                message = "Provider rate limit exceeded (HTTP 429)."
            elif 500 <= exc.code <= 599:
                message = f"Provider server error (HTTP {exc.code})."
            else:
                message = f"Provider returned HTTP {exc.code}."
            raise ProviderError(message) from exc
        except (URLError, TimeoutError, OSError) as exc:
            raise ProviderError(
                f"Provider connection failed: {exc}"
            ) from exc
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise ProviderError(
                "Provider returned invalid JSON."
            ) from exc

        if not isinstance(data, dict):
            raise ProviderError("Provider response has an unexpected format.")

        choices = data.get("choices")

        if not isinstance(choices, list) or not choices:
            raise ProviderError(
                "Provider response has an unexpected format (missing choices)."
            )

        choice = choices[0]

        if not isinstance(choice, dict):
            raise ProviderError("Provider response has an unexpected choice format.")

        finish_reason = choice.get("finish_reason")

        if finish_reason == "length":
            raise ProviderError(
                "Provider response was truncated because the token limit was reached."
            )

        if finish_reason == "content_filter":
            raise ProviderError(
                "Provider response was blocked by a content filter."
            )

        if finish_reason != "stop":
            raise ProviderError(
                f"Provider returned an incomplete response (finish_reason: {finish_reason})."
            )

        message = choice.get("message")

        if not isinstance(message, dict):
            raise ProviderError("Provider response has an unexpected message format.")

        content = message.get("content")

        if not isinstance(content, str) or not content.strip():
            raise ProviderError("Provider returned an empty response.")

        return content.strip()
