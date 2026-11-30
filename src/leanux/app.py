import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw

from leanux.window import MainWindow


class LeanuxApplication(Adw.Application):
    def __init__(self):
        super().__init__(
            application_id="io.github.kingpinisroot.LeanuxQuickCommand"
        )

    def do_activate(self):
        window = self.props.active_window

        if window is None:
            window = MainWindow(self)

        window.present()


def main():
    app = LeanuxApplication()
    return app.run(None)


if __name__ == "__main__":
    raise SystemExit(main())
