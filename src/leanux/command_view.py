import threading

from gi.repository import Gtk, Gdk, GLib

from leanux.config import load_config
from leanux.provider import OpenAICompatibleProvider
from leanux.generator import CommandGenerator


class CommandView(Gtk.Box):
    def __init__(self):
        super().__init__(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=6,
        )

        self._request_id = 0
        self.current_result = None

        self.set_margin_top(6)
        self.set_margin_bottom(6)
        self.set_margin_start(14)
        self.set_margin_end(14)

        self.prompt = Gtk.Entry()
        self.prompt.set_hexpand(True)
        self.prompt.set_size_request(-1, 32)
        self.prompt.set_has_frame(False)
        self.prompt.connect("activate", self._on_generate)
        self.append(self.prompt)

        self.result_revealer = Gtk.Revealer()
        self.result_revealer.set_transition_type(
            Gtk.RevealerTransitionType.SLIDE_DOWN
        )
        self.result_revealer.set_transition_duration(180)

        result_row = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=8,
        )

        self.output = Gtk.Entry()
        self.output.set_editable(False)
        self.output.set_hexpand(True)
        self.output.set_has_frame(False)
        result_row.append(self.output)

        self.copy_button = Gtk.Button()
        self.copy_button.set_icon_name("edit-copy-symbolic")
        self.copy_button.set_tooltip_text("Befehl kopieren")
        self.copy_button.add_css_class("flat")
        self.copy_button.set_sensitive(False)
        self.copy_button.connect("clicked", self._on_copy)
        result_row.append(self.copy_button)

        self.result_revealer.set_child(result_row)
        self.append(self.result_revealer)

        self.key_controller = Gtk.EventControllerKey()
        self.key_controller.connect("key-pressed", self._on_key_pressed)
        self.add_controller(self.key_controller)

    def _on_generate(self, entry):
        prompt = entry.get_text().strip()

        if not prompt or not entry.get_sensitive():
            return

        self._request_id += 1
        request_id = self._request_id

        self.current_result = None
        self.copy_button.set_sensitive(False)
        self.output.set_text("...")
        self.result_revealer.set_reveal_child(True)
        self.prompt.set_sensitive(False)

        window = self.get_root()
        if window:
            window.set_default_size(420, 100)

        threading.Thread(
            target=self._generate_worker,
            args=(request_id, prompt),
            daemon=True,
        ).start()

    def _generate_worker(self, request_id, prompt):
        result = None
        error = None

        try:
            config = load_config()
            provider = OpenAICompatibleProvider(config)
            generator = CommandGenerator(provider)
            result = generator.generate(prompt)
        except Exception as exc:
            error = str(exc)

        GLib.idle_add(
            self._finish_generation,
            request_id,
            result,
            error,
        )

    def _finish_generation(self, request_id, result, error):
        if request_id != self._request_id:
            return GLib.SOURCE_REMOVE

        self.prompt.set_sensitive(True)
        self.prompt.grab_focus()

        if error:
            self.current_result = None
            self.output.set_text(f"Fehler: {error}")
            self.copy_button.set_sensitive(False)
            return GLib.SOURCE_REMOVE

        self.current_result = result
        self.output.set_text(result.content)
        self.copy_button.set_sensitive(result.kind == "command")

        return GLib.SOURCE_REMOVE

    def _on_copy(self, _button):
        if not self.current_result or self.current_result.kind != "command":
            return

        self._set_clipboard_text(self.current_result.content)

    def _set_clipboard_text(self, content):
        clipboard = Gdk.Display.get_default().get_clipboard()
        clipboard.set(content)

    def _on_key_pressed(self, _controller, keyval, _keycode, _state):
        if keyval != Gdk.KEY_Escape:
            return False

        self._request_id += 1
        self.current_result = None

        self.prompt.set_text("")
        self.prompt.set_sensitive(True)
        self.output.set_text("")
        self.copy_button.set_sensitive(False)
        self.result_revealer.set_reveal_child(False)

        window = self.get_root()
        if window:
            window.set_default_size(420, 52)

        return True
