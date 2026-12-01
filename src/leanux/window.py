import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gdk, Gtk

from leanux.command_view import CommandView


CSS = """
window {
    background-color: transparent;
}

.main-container {
    background-color: #1e1e1e;
    border-radius: 16px;
    border: 1px solid #333333;
    padding: 16px;
}

.input-box {
    background-color: #2b2b2b;
    border-radius: 12px;
    padding: 12px;
    border: 1px solid transparent;
}

.input-box:focus-within {
    border-color: #555555;
}

textview,
textview text {
    background-color: transparent;
    color: #ffffff;
    font-size: 16px;
    caret-color: #ffffff;
}

.output-header {
    color: #888888;
    font-size: 11px;
    font-weight: bold;
}

.command-label {
    font-family: monospace;
    color: #a6e3a1;
    font-size: 14px;
}

button.copy-btn {
    background-color: transparent;
    color: #888888;
    padding: 4px;
    min-height: 28px;
    min-width: 28px;
}

button.copy-btn:hover {
    color: #ffffff;
    background-color: #333333;
}
"""


class MainWindow(Adw.ApplicationWindow):
    def __init__(self, application):
        super().__init__(application=application)

        self.set_title("Leanux QuickCommand")
        self.set_default_size(620, 130)
        self.set_resizable(False)
        self.set_decorated(False)

        self._css_provider = Gtk.CssProvider()
        self._css_provider.load_from_data(CSS.encode("utf-8"))

        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(),
            self._css_provider,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
        )

        shadow_box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
        )
        shadow_box.set_margin_top(10)
        shadow_box.set_margin_bottom(10)
        shadow_box.set_margin_start(10)
        shadow_box.set_margin_end(10)

        self.main_container = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=16,
        )
        self.main_container.add_css_class("main-container")

        shadow_box.append(self.main_container)
        self.set_content(shadow_box)

        self.command_view = CommandView()
        self.main_container.append(self.command_view)
