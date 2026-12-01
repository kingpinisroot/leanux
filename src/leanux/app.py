try:
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw
except (ImportError, ValueError) as exc:
    raise SystemExit(
        "GUI benötigt PyGObject, GTK 4 und libadwaita. "
        "Installationshinweise stehen in der README."
    ) from exc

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
