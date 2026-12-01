import json
from urllib.error import HTTPError, URLError
from urllib.request import BaseHandler, Request, HTTPRedirectHandler, ProxyHandler, build_opener


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def urlopen(request, timeout):
    handlers: list[BaseHandler] = [NoRedirect()]
    if request.full_url.startswith("http://"):
        handlers.append(ProxyHandler({}))
    return build_opener(*handlers).open(request, timeout=timeout)

from leanux.config import ProviderConfig
from leanux.errors import ProviderError


MAX_RESPONSE_BYTES = 1024 * 1024

SYSTEM_PROMPT = """You are Leanux QuickCommand.

Turn the user's request into exactly one Bash command for manual review.
You never execute commands yourself.

Answer with exactly one line, using one of three response types:

1. Command (default): exactly one Bash command. Prefix with COMMAND: when it ends in ?.
   - No Markdown, no code fences, no explanations, no alternatives.
   - No command chaining with ";", "&&", "||", backticks or "$(...)"; pipelines with "|" are allowed.
   - If a detail is missing but a sensible default exists, choose that default
     (for example the current directory "." for searches that specify no directory).
   - Do not invent file paths, hostnames or system state; use a clear placeholder
     such as "file.txt" only when the user has not provided a specific value.
   - Prefer safe, non-destructive commands.

2. Clarification: only if an essential piece of information is missing and no
   sensible default exists. Exactly one short question in the user's language,
   ending with "?".

3. Declined: only if the request cannot be answered safely (for example clearly
   destructive intent). The line must start with "DECLINED:" followed by a
   short reason.

Never ask a question or decline when a reasonable command exists.
Never claim that a command was executed.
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
                "User-Agent": "curl/8.5.0",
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
            if 300 <= exc.code < 400:
                error_message = f"Provider redirect rejected (HTTP {exc.code})."
            elif exc.code == 429:
                error_message = "Provider rate limit exceeded (HTTP 429)."
            elif 500 <= exc.code <= 599:
                error_message = f"Provider server error (HTTP {exc.code})."
            else:
                error_message = f"Provider returned HTTP {exc.code}."
            raise ProviderError(error_message) from exc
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
