import threading

from gi.repository import Gtk, Gdk, GLib

from leanux.config import load_config
from leanux.provider import OpenAICompatibleProvider
from leanux.generator import CommandGenerator


class PromptTextView(Gtk.TextView):
    """Gtk.TextView with the set_text convenience API used by Leanux."""

    def set_text(self, text):
        self.get_buffer().set_text(text)

    def get_text(self):
        buffer = self.get_buffer()
        return buffer.get_text(
            buffer.get_start_iter(),
            buffer.get_end_iter(),
            False,
        )


class CommandView(Gtk.Box):
    def __init__(self):
        super().__init__(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=16,
        )

        self._request_id = 0
        self._copy_timeout_id = None
        self.current_result = None

        # INPUT
        self.input_box = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=12,
        )
        self.input_box.add_css_class("input-box")

        star_icon = Gtk.Label(label="✨")
        star_icon.set_valign(Gtk.Align.START)
        self.input_box.append(star_icon)

        self.prompt = PromptTextView()
        self.prompt.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.prompt.set_size_request(-1, 84)
        self.prompt.set_hexpand(True)
        self.prompt.set_vexpand(False)
        self.prompt.set_top_margin(4)
        self.prompt.set_bottom_margin(4)

        self.input_box.append(self.prompt)
        self.append(self.input_box)

        # OUTPUT
        self.result_revealer = Gtk.Revealer()
        self.result_revealer.set_transition_type(
            Gtk.RevealerTransitionType.SLIDE_DOWN
        )
        self.result_revealer.set_transition_duration(180)

        self.output_box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=8,
        )
        self.output_box.add_css_class("input-box")

        output_header = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=8,
        )

        bash_label = Gtk.Label(label="BASH OUTPUT")
        bash_label.add_css_class("output-header")
        bash_label.set_xalign(0)

        output_header.append(bash_label)

        self.copy_button = Gtk.Button(
            icon_name="edit-copy-symbolic",
        )
        self.copy_button.add_css_class("copy-btn")
        self.copy_button.set_tooltip_text("Befehl kopieren")
        self.copy_button.set_halign(Gtk.Align.END)
        self.copy_button.set_hexpand(True)
        self.copy_button.set_sensitive(False)
        self.copy_button.connect("clicked", self._on_copy)

        output_header.append(self.copy_button)
        self.output_box.append(output_header)

        self.output = Gtk.Label(label="")
        self.output.add_css_class("command-label")
        self.output.set_xalign(0)
        self.output.set_yalign(0)
        self.output.set_wrap(True)
        self.output.set_selectable(True)

        self.output_box.append(self.output)

        self.result_revealer.set_child(self.output_box)
        self.append(self.result_revealer)

        # KEYBOARD
        self.key_controller = Gtk.EventControllerKey()
        self.key_controller.connect(
            "key-pressed",
            self._on_key_pressed,
        )
        self.prompt.add_controller(self.key_controller)

    def _get_prompt_text(self):
        buffer = self.prompt.get_buffer()
        return buffer.get_text(
            buffer.get_start_iter(),
            buffer.get_end_iter(),
            False,
        )

    def _on_key_pressed(self, _controller, keyval, _keycode, state):
        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            if state & Gdk.ModifierType.SHIFT_MASK:
                return False

            self._on_generate()
            return True

        if keyval == Gdk.KEY_Escape:
            self._request_id += 1
            self.current_result = None

            self.prompt.get_buffer().set_text("")
            self.prompt.set_sensitive(True)
            self.output.set_text("")
            self.copy_button.set_sensitive(False)
            self._reset_copy_icon()
            self.result_revealer.set_reveal_child(False)

            window = self.get_root()
            if window:
                window.set_default_size(620, 130)

            return True

        return False

    def _on_generate(self, _widget=None):
        prompt = self._get_prompt_text().strip()

        if not prompt or not self.prompt.get_sensitive():
            return

        self._request_id += 1
        request_id = self._request_id

        self.current_result = None
        self.copy_button.set_sensitive(False)
        self._reset_copy_icon()

        self.output.set_text("...")
        self.result_revealer.set_reveal_child(True)
        self.prompt.set_sensitive(False)

        window = self.get_root()
        if window:
            window.set_default_size(620, 190)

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

    def _on_copy(self, button=None):
        if (
            not self.current_result
            or self.current_result.kind != "command"
        ):
            return

        if button is None:
            button = self.copy_button

        self._set_clipboard_text(self.current_result.content)

        button.set_icon_name("object-select-symbolic")
        button.set_tooltip_text("Kopiert")

        if self._copy_timeout_id is not None:
            GLib.source_remove(self._copy_timeout_id)

        self._copy_timeout_id = GLib.timeout_add(
            1000,
            self._reset_copy_icon,
        )

    def _set_clipboard_text(self, content):
        clipboard = Gdk.Display.get_default().get_clipboard()
        clipboard.set(content)

    def _reset_copy_icon(self):
        self.copy_button.set_icon_name("edit-copy-symbolic")
        self.copy_button.set_tooltip_text("Befehl kopieren")
        self._copy_timeout_id = None
        return GLib.SOURCE_REMOVE
