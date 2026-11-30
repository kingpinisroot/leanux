import gi

gi.require_version("Adw", "1")

from gi.repository import Adw

from leanux.command_view import CommandView


class MainWindow(Adw.ApplicationWindow):
    def __init__(self, application):
        super().__init__(application=application)

        self.set_title("Leanux QuickCommand")
        self.set_default_size(420, 52)
        self.set_resizable(False)

        self.set_content(CommandView())
