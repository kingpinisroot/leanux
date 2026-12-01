from dataclasses import dataclass
from pathlib import Path
import math
import ipaddress
import os
import re
import tomllib
from urllib.parse import urlsplit

from leanux.errors import ConfigurationError


CONFIG_PATH = Path.home() / ".config" / "leanux" / "config.toml"

UNRESOLVED_ENV = re.compile(r"\$(?:[A-Za-z_][A-Za-z0-9_]*|\{[^}]+\})")


def _validate_base_url(base_url: str) -> None:
    try:
        parsed_url = urlsplit(base_url)
        hostname = parsed_url.hostname
        parsed_url.port
    except ValueError as exc:
        raise ConfigurationError(f"Invalid provider URL: {exc}") from exc
    if (parsed_url.scheme not in {"http", "https"} or not parsed_url.netloc
            or not hostname or parsed_url.username is not None
            or parsed_url.password is not None or parsed_url.query or parsed_url.fragment):
        raise ConfigurationError(
            "Provider URL must be a valid HTTP(S) URL without credentials, query or fragment."
        )
    if parsed_url.scheme == "http":
        try:
            local = ipaddress.ip_address(hostname).is_loopback
        except ValueError:
            local = hostname == "localhost"
        if not local:
            raise ConfigurationError("Remote provider URLs require HTTPS.")


@dataclass(frozen=True)
class ProviderConfig:
    base_url: str
    api_key: str
    model: str
    timeout: float = 30.0

    def __post_init__(self) -> None:
        _validate_base_url(self.base_url)


def load_config(path: Path = CONFIG_PATH) -> ProviderConfig:
    if not path.is_file():
        raise ConfigurationError(f"Configuration not found: {path}")

    try:
        with path.open("rb") as file:
            data = tomllib.load(file)

        if not isinstance(data, dict):
            raise ConfigurationError("Configuration root must be a TOML table.")

        provider = data.get("provider")

        if not isinstance(provider, dict):
            raise ConfigurationError("Missing or invalid [provider] section.")

        base_url = provider.get("base_url")
        api_key = provider.get("api_key")
        model = provider.get("model")
        raw_timeout = provider.get("timeout", 30.0)

        if not isinstance(base_url, str) or not isinstance(api_key, str) or not isinstance(model, str):
            raise ConfigurationError(
                "base_url, api_key and model must be strings."
            )

        base_url = base_url.strip().rstrip("/")
        api_key = os.path.expandvars(api_key).strip()
        model = model.strip()

        if not base_url or not api_key or not model:
            raise ConfigurationError(
                "Provider configuration contains empty values."
            )

        if UNRESOLVED_ENV.search(api_key):
            raise ConfigurationError(
                "API key contains an unresolved environment variable."
            )

        if isinstance(raw_timeout, bool) or not isinstance(raw_timeout, (int, float)):
            raise ConfigurationError("Timeout must be a number.")

        timeout = float(raw_timeout)

        if not math.isfinite(timeout) or timeout <= 0:
            raise ConfigurationError(
                "Timeout must be a finite number greater than zero."
            )

        return ProviderConfig(
            base_url=base_url,
            api_key=api_key,
            model=model,
            timeout=timeout,
        )

    except ConfigurationError:
        raise
    except (OSError, tomllib.TOMLDecodeError, KeyError, ValueError, TypeError) as exc:
        raise ConfigurationError(
            f"Invalid configuration: {exc}"
        ) from exc
