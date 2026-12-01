import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.error import URLError

import pytest

from leanux.config import ProviderConfig
from leanux.errors import ProviderError
from leanux.provider import OpenAICompatibleProvider, MAX_RESPONSE_BYTES


class MockHandler(BaseHTTPRequestHandler):
    response_status = 200
    response_body = {
        "choices": [
            {"message": {"content": "grep -Rni 'version' ."}, "finish_reason": "stop"}
        ]
    }
    response_raw = None
    last_request = None

    def do_POST(self):
        length = int(self.headers["Content-Length"])
        body = self.rfile.read(length)

        type(self).last_request = {
            "path": self.path,
            "authorization": self.headers.get("Authorization"),
            "payload": json.loads(body),
        }

        if type(self).response_raw is not None:
            response = type(self).response_raw
        else:
            response = json.dumps(type(self).response_body).encode()

        self.send_response(type(self).response_status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(response)))
        self.end_headers()

        try:
            self.wfile.write(response)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def log_message(self, *_args):
        pass


@pytest.fixture
def mock_server():
    MockHandler.response_status = 200
    MockHandler.response_body = {
        "choices": [
            {"message": {"content": "grep -Rni 'version' ."}, "finish_reason": "stop"}
        ]
    }
    MockHandler.response_raw = None
    MockHandler.last_request = None

    server = HTTPServer(("127.0.0.1", 0), MockHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    yield f"http://127.0.0.1:{server.server_port}/v1"

    server.shutdown()
    thread.join()
    server.server_close()


def make_provider(base_url):
    config = ProviderConfig(
        base_url=base_url,
        api_key="test-secret",
        model="test-model",
        timeout=3,
    )
    return OpenAICompatibleProvider(config)


def test_generate_success(mock_server):
    provider = make_provider(mock_server)
    assert provider.generate("Find the latest version") == "grep -Rni 'version' ."


def test_request_authentication(mock_server):
    make_provider(mock_server).generate("Find a version")
    assert MockHandler.last_request["authorization"] == "Bearer test-secret"


def test_request_payload(mock_server):
    make_provider(mock_server).generate("Find a version")
    request = MockHandler.last_request
    assert request["path"] == "/v1/chat/completions"
    assert request["payload"]["model"] == "test-model"
    assert request["payload"]["stream"] is False
    assert request["payload"]["messages"][1]["content"] == "Find a version"


def test_http_error(mock_server):
    MockHandler.response_status = 401
    with pytest.raises(ProviderError, match="HTTP 401"):
        make_provider(mock_server).generate("Find a version")


def test_rate_limit_error(mock_server):
    MockHandler.response_status = 429
    with pytest.raises(ProviderError, match="rate limit.*429"):
        make_provider(mock_server).generate("Find a version")


@pytest.mark.parametrize("status", [500, 502, 503, 504])
def test_server_errors(mock_server, status):
    MockHandler.response_status = status
    with pytest.raises(ProviderError, match=f"server error.*{status}"):
        make_provider(mock_server).generate("Find a version")


def test_invalid_json(mock_server):
    MockHandler.response_raw = b"{invalid json"
    with pytest.raises(ProviderError, match="invalid JSON"):
        make_provider(mock_server).generate("Find a version")


def test_oversized_response_is_rejected(mock_server):
    MockHandler.response_raw = b"x" * (MAX_RESPONSE_BYTES + 1)
    with pytest.raises(ProviderError, match="1 MiB"):
        make_provider(mock_server).generate("Find a version")


def test_invalid_response(mock_server):
    MockHandler.response_body = {"unexpected": "format"}
    with pytest.raises(ProviderError, match="unexpected format"):
        make_provider(mock_server).generate("Find a version")


def test_non_object_response(mock_server):
    MockHandler.response_body = []
    with pytest.raises(ProviderError, match="unexpected format"):
        make_provider(mock_server).generate("Find a version")


def test_invalid_choices_type(mock_server):
    MockHandler.response_body = {"choices": "invalid"}
    with pytest.raises(ProviderError, match="missing choices"):
        make_provider(mock_server).generate("Find a version")


def test_invalid_choice_type(mock_server):
    MockHandler.response_body = {"choices": ["invalid"]}
    with pytest.raises(ProviderError, match="choice format"):
        make_provider(mock_server).generate("Find a version")


def test_invalid_message_type(mock_server):
    MockHandler.response_body = {
        "choices": [{"message": "invalid", "finish_reason": "stop"}]
    }
    with pytest.raises(ProviderError, match="message format"):
        make_provider(mock_server).generate("Find a version")


def test_invalid_content_type(mock_server):
    MockHandler.response_body = {
        "choices": [{"message": {"content": 123}, "finish_reason": "stop"}]
    }
    with pytest.raises(ProviderError, match="empty response"):
        make_provider(mock_server).generate("Find a version")


def test_empty_prompt(mock_server):
    with pytest.raises(ProviderError, match="empty"):
        make_provider(mock_server).generate("   ")


def test_truncated_response_is_rejected(mock_server):
    MockHandler.response_body = {
        "choices": [{
            "message": {"content": "find . -type"},
            "finish_reason": "length",
        }]
    }
    with pytest.raises(ProviderError, match="truncated"):
        make_provider(mock_server).generate("Find files")


def test_content_filter_response_is_rejected(mock_server):
    MockHandler.response_body = {
        "choices": [{
            "message": {"content": ""},
            "finish_reason": "content_filter",
        }]
    }
    with pytest.raises(ProviderError, match="content filter"):
        make_provider(mock_server).generate("Find files")


def test_missing_finish_reason_is_rejected(mock_server):
    MockHandler.response_body = {
        "choices": [{
            "message": {"content": "find ."},
        }]
    }
    with pytest.raises(ProviderError, match="incomplete response"):
        make_provider(mock_server).generate("Find files")


def test_timeout_is_wrapped_as_provider_error(mock_server, monkeypatch):
    import leanux.provider as provider_module

    def raise_timeout(*_args, **_kwargs):
        raise TimeoutError("timed out")

    monkeypatch.setattr(provider_module, "urlopen", raise_timeout)

    with pytest.raises(ProviderError, match="connection failed"):
        make_provider(mock_server).generate("Find files")


def test_connection_reset_is_wrapped_as_provider_error(mock_server, monkeypatch):
    import leanux.provider as provider_module

    def raise_connection_error(*_args, **_kwargs):
        raise URLError("connection reset")

    monkeypatch.setattr(provider_module, "urlopen", raise_connection_error)

    with pytest.raises(ProviderError, match="connection failed"):
        make_provider(mock_server).generate("Find files")


def test_redirect_is_rejected_without_forwarding_authorization():
    forwarded = []

    class RedirectHandler(MockHandler):
        def do_POST(self):
            self.send_response(302)
            self.send_header('Location', '/captured')
            self.end_headers()

        def do_GET(self):
            forwarded.append(self.headers.get('Authorization'))
            self.send_response(200)
            self.end_headers()

    server = HTTPServer(('127.0.0.1', 0), RedirectHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with pytest.raises(ProviderError, match='redirect rejected'):
            make_provider(f'http://127.0.0.1:{server.server_port}/v1').generate('test')
        assert forwarded == []
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


def test_local_http_does_not_use_environment_proxy(monkeypatch):
    from urllib.request import ProxyHandler, Request
    import leanux.provider as module
    handlers = []

    class Opener:
        def open(self, request, timeout):
            return 'ok'

    def fake_build_opener(*args):
        handlers.extend(args)
        return Opener()

    monkeypatch.setattr(module, 'build_opener', fake_build_opener)
    assert module.urlopen(Request('http://localhost:8000/v1'), 3) == 'ok'
    assert any(isinstance(handler, ProxyHandler) and handler.proxies == {} for handler in handlers)
