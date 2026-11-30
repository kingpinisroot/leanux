import gi
gi.require_version("Gtk", "4.0")
import pytest
from gi.repository import Gtk, Gdk

from leanux.command_view import CommandView
from leanux.command import CommandResult


@pytest.fixture
def view():
    return CommandView()


def test_escape_resets_view(view):
    view.prompt.set_text("Zeige RAM")
    view.output.set_text("free -h")
    view.result_revealer.set_reveal_child(True)
    view.copy_button.set_sensitive(True)
    view.current_result = CommandResult("command", "free -h")

    handled = view._on_key_pressed(
        None, Gdk.KEY_Escape, 0, Gdk.ModifierType(0)
    )

    assert handled is True
    assert view.prompt.get_text() == ""
    assert view.output.get_text() == ""
    assert view.copy_button.get_sensitive() is False
    assert view.result_revealer.get_reveal_child() is False
    assert view.current_result is None


def test_copy_ignores_clarification(view):
    view.current_result = CommandResult(
        "clarification",
        "Welches Verzeichnis?"
    )

    view._on_copy(None)

    assert view.current_result.kind == "clarification"


def test_copy_ignores_missing_result(view):
    view.current_result = None

    view._on_copy(None)

    assert view.current_result is None


def test_finish_generation_displays_command(view):
    result = CommandResult("command", "free -h")

    view._finish_generation(0, result, None)

    assert view.output.get_text() == "free -h"
    assert view.copy_button.get_sensitive() is True
    assert view.current_result == result


def test_finish_generation_displays_clarification(view):
    result = CommandResult("clarification", "Welches Verzeichnis?")

    view._finish_generation(0, result, None)

    assert view.output.get_text() == "Welches Verzeichnis?"
    assert view.copy_button.get_sensitive() is False


def test_finish_generation_displays_error(view):
    view._finish_generation(0, None, "Provider unavailable")

    assert view.output.get_text() == "Fehler: Provider unavailable"
    assert view.copy_button.get_sensitive() is False
    assert view.current_result is None


def test_stale_request_is_ignored(view):
    view._request_id = 2
    view.output.set_text("Aktuelles Ergebnis")

    result = CommandResult("command", "free -h")

    view._finish_generation(1, result, None)

    assert view.output.get_text() == "Aktuelles Ergebnis"
    assert view.current_result is None


def test_current_request_is_processed(view):
    view._request_id = 2
    result = CommandResult("command", "free -h")

    view._finish_generation(2, result, None)

    assert view.output.get_text() == "free -h"
    assert view.current_result == result


def test_copy_sends_exact_command_to_clipboard(view, monkeypatch):
    copied = []
    monkeypatch.setattr(view, "_set_clipboard_text", copied.append)

    view.current_result = CommandResult(
        "command",
        "find . -type f -name '*.log'"
    )

    view._on_copy(None)

    assert copied == ["find . -type f -name '*.log'"]


def test_copy_does_not_send_clarification_to_clipboard(view, monkeypatch):
    copied = []
    monkeypatch.setattr(view, "_set_clipboard_text", copied.append)

    view.current_result = CommandResult(
        "clarification",
        "Welches Verzeichnis?"
    )

    view._on_copy(None)

    assert copied == []


def test_copy_does_not_send_empty_result_to_clipboard(view, monkeypatch):
    copied = []
    monkeypatch.setattr(view, "_set_clipboard_text", copied.append)

    view.current_result = None

    view._on_copy(None)

    assert copied == []


def test_worker_dispatches_result_through_glib(view, monkeypatch):
    import leanux.command_view as command_view

    dispatched = []

    class FakeProvider:
        def __init__(self, config):
            pass

    class FakeGenerator:
        def __init__(self, provider):
            pass

        def generate(self, prompt):
            assert prompt == "Zeige RAM"
            return CommandResult("command", "free -h")

    monkeypatch.setattr(command_view, "load_config", lambda: object())
    monkeypatch.setattr(command_view, "OpenAICompatibleProvider", FakeProvider)
    monkeypatch.setattr(command_view, "CommandGenerator", FakeGenerator)
    monkeypatch.setattr(
        command_view.GLib,
        "idle_add",
        lambda callback, *args: dispatched.append((callback, args)),
    )

    view._generate_worker(7, "Zeige RAM")

    assert len(dispatched) == 1

    callback, args = dispatched[0]

    assert callback == view._finish_generation
    assert args[0] == 7
    assert args[1] == CommandResult("command", "free -h")
    assert args[2] is None


def test_worker_dispatches_provider_errors_through_glib(view, monkeypatch):
    import leanux.command_view as command_view

    dispatched = []

    def fail_config():
        raise RuntimeError("Provider unavailable")

    monkeypatch.setattr(command_view, "load_config", fail_config)
    monkeypatch.setattr(
        command_view.GLib,
        "idle_add",
        lambda callback, *args: dispatched.append((callback, args)),
    )

    view._generate_worker(8, "Zeige RAM")

    assert len(dispatched) == 1

    callback, args = dispatched[0]

    assert callback == view._finish_generation
    assert args[0] == 8
    assert args[1] is None
    assert args[2] == "Provider unavailable"


def test_worker_error_does_not_produce_a_command(view, monkeypatch):
    import leanux.command_view as command_view

    dispatched = []

    monkeypatch.setattr(
        command_view,
        "load_config",
        lambda: (_ for _ in ()).throw(RuntimeError("Configuration missing")),
    )
    monkeypatch.setattr(
        command_view.GLib,
        "idle_add",
        lambda callback, *args: dispatched.append((callback, args)),
    )

    view._generate_worker(9, "Zeige RAM")

    assert dispatched[0][1][1] is None
    assert dispatched[0][1][2] == "Configuration missing"


def test_generate_starts_background_thread(view, monkeypatch):
    import leanux.command_view as command_view

    started = []

    class FakeThread:
        def __init__(self, *, target, args, daemon):
            self.target = target
            self.args = args
            self.daemon = daemon

        def start(self):
            started.append(self)

    monkeypatch.setattr(command_view.threading, "Thread", FakeThread)

    view.prompt.set_text("Zeige RAM")
    view._on_generate(view.prompt)

    assert len(started) == 1

    thread = started[0]

    assert thread.target == view._generate_worker
    assert thread.args == (1, "Zeige RAM")
    assert thread.daemon is True

    assert view.prompt.get_sensitive() is False
    assert view.output.get_text() == "..."
    assert view.result_revealer.get_reveal_child() is True
    assert view.copy_button.get_sensitive() is False


def test_generate_ignores_empty_prompt(view, monkeypatch):
    import leanux.command_view as command_view

    started = []

    monkeypatch.setattr(
        command_view.threading,
        "Thread",
        lambda **kwargs: started.append(kwargs),
    )

    view.prompt.set_text("   ")
    view._on_generate(view.prompt)

    assert started == []
    assert view.prompt.get_sensitive() is True


def test_generate_ignores_disabled_entry(view, monkeypatch):
    import leanux.command_view as command_view

    started = []

    monkeypatch.setattr(
        command_view.threading,
        "Thread",
        lambda **kwargs: started.append(kwargs),
    )

    view.prompt.set_text("Zeige RAM")
    view.prompt.set_sensitive(False)
    view._on_generate(view.prompt)

    assert started == []
