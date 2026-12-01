import pytest

from leanux.config import load_config, ProviderConfig
from leanux.errors import ConfigurationError


def test_load_valid_config(tmp_path):
    config_file = tmp_path / "config.toml"
    config_file.write_text(
        """
[provider]
base_url = "http://localhost:20128/v1/"
api_key = "test-key"
model = "test-model"
timeout = 20
"""
    )

    config = load_config(config_file)

    assert config.base_url == "http://localhost:20128/v1"
    assert config.api_key == "test-key"
    assert config.model == "test-model"
    assert config.timeout == 20


def test_missing_config_raises(tmp_path):
    with pytest.raises(ConfigurationError):
        load_config(tmp_path / "missing.toml")


def test_empty_api_key_raises(tmp_path):
    config_file = tmp_path / "config.toml"
    config_file.write_text(
        """
[provider]
base_url = "http://localhost:20128/v1"
api_key = ""
model = "test-model"
"""
    )

    with pytest.raises(ConfigurationError):
        load_config(config_file)


def test_invalid_timeout_raises(tmp_path):
    config_file = tmp_path / "config.toml"
    config_file.write_text(
        """
[provider]
base_url = "http://localhost:20128/v1"
api_key = "test-key"
model = "test-model"
timeout = 0
"""
    )

    with pytest.raises(ConfigurationError):
        load_config(config_file)


def write_config(tmp_path, *, base_url="http://localhost:20128/v1",
                 api_key="test-key", model="test-model", timeout=None):
    config_file = tmp_path / "config.toml"
    timeout_line = f"\ntimeout = {timeout}" if timeout is not None else ""
    config_file.write_text(
        f'[provider]\nbase_url = "{base_url}"\n'
        f'api_key = "{api_key}"\nmodel = "{model}"{timeout_line}\n'
    )
    return config_file


def test_unresolved_environment_variable_raises(tmp_path, monkeypatch):
    monkeypatch.delenv("LEANUX_TEST_KEY", raising=False)
    path = write_config(tmp_path, api_key="${LEANUX_TEST_KEY}")

    with pytest.raises(ConfigurationError, match="unresolved environment"):
        load_config(path)


def test_environment_variable_is_expanded(tmp_path, monkeypatch):
    monkeypatch.setenv("LEANUX_TEST_KEY", "expanded-secret")
    path = write_config(tmp_path, api_key="${LEANUX_TEST_KEY}")

    assert load_config(path).api_key == "expanded-secret"


@pytest.mark.parametrize("url", [
    "ftp://example.com/v1",
    "not-a-url",
    "http:///missing-host",
    "http://user:password@example.com/v1",
    "http://example.com/v1?token=secret",
    "http://example.com/v1#fragment",
    "http://example.com:invalid/v1",
])
def test_invalid_provider_url_raises(tmp_path, url):
    path = write_config(tmp_path, base_url=url)

    with pytest.raises(ConfigurationError):
        load_config(path)


@pytest.mark.parametrize("timeout", ["nan", "inf", "-inf", "-1"])
def test_non_finite_or_negative_timeout_raises(tmp_path, timeout):
    path = write_config(tmp_path, timeout=timeout)

    with pytest.raises(ConfigurationError):
        load_config(path)


def test_zero_timeout_raises(tmp_path):
    path = write_config(tmp_path, timeout="0")

    with pytest.raises(ConfigurationError):
        load_config(path)


def test_invalid_provider_section_raises(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('provider = "invalid"\n')

    with pytest.raises(ConfigurationError, match="provider"):
        load_config(path)


def test_non_string_model_raises(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(
        '[provider]\nbase_url = "http://localhost:20128/v1"\n'
        'api_key = "test-key"\nmodel = 123\n'
    )

    with pytest.raises(ConfigurationError, match="strings"):
        load_config(path)


@pytest.mark.parametrize('url', ['http://example.org/v1', 'http://192.168.1.1/v1', 'http://localhost.example.org/v1'])
def test_remote_http_is_rejected(tmp_path, url):
    with pytest.raises(ConfigurationError, match='HTTPS'):
        load_config(write_config(tmp_path, base_url=url))


@pytest.mark.parametrize('url', ['http://127.0.0.1:8000/v1', 'http://[::1]:8000/v1', 'https://example.org/v1'])
def test_https_and_loopback_http_are_allowed(tmp_path, url):
    assert load_config(write_config(tmp_path, base_url=url)).base_url == url


def test_direct_provider_config_rejects_remote_http():
    with pytest.raises(ConfigurationError, match='HTTPS'):
        ProviderConfig('http://example.org/v1', 'secret', 'model')
