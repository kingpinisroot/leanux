# Leanux QuickCommand v0.2.0 — Global GNOME Hotkey Integration
## Architecture & Implementation Specification

| | |
|---|---|
| **Baseline** | `v0.1.0` (tag `v0.1.0`, commit `997bb98`) |
| **Scope** | Configurable global keyboard shortcut to open Leanux QuickCommand; CLI management flags `--setup-hotkey`, `--remove-hotkey`, `--hotkey-status` |
| **GNOME baseline** | GNOME 42+ (platform floor: GTK 4.6 / GLib 2.72 / libadwaita 1.1 / PyGObject 3.42 — Section 2.3; schema facts verified against `gnome-settings-daemon 42.1` and `gsettings-desktop-schemas 42.0` release tarballs) |
| **Status** | **Approved — Revision 2 (final)**: the default accelerator is finalized to `<Super><Alt>space` per the approval; all other Revision 2 corrections stand (GTK 4.6-safe close handling, CLI validation order, executable resolution, lazy imports, conflict-scan `unknown` semantics, inline Mermaid diagrams, `force` parameter removal, status exit code, version floor). Conflict detection remains mandatory; availability of the default accelerator is never assumed. Section 11 governs the six-phase implementation order, and each phase stops for independent review. |
| **Notation** | **[VERIFIED]** = observed in the repository or in the cited upstream sources. **[PROPOSED]** = design decision for v0.2.0. **[OPEN]** = requires a decision before coding (Section 12). |

---

## 1. Existing Architecture Findings

All findings in this section were read directly from the repository at tag `v0.1.0`. Line numbers refer to the files as checked out at that tag.

### 1.1 Module map

**[VERIFIED]** Package `src/leanux/`, entry points in `pyproject.toml` (`leanux = leanux.cli:main`, `leanux-gui = leanux.app:main`, `leanux-cli = leanux.cli:main`); `dependencies = []` — PyGObject/GTK are system requirements, not pip dependencies:

| Module | Role |
|---|---|
| `cli.py` | Terminal entry point: one-shot mode, interactive mode, Bash-integration management flags. German user-facing strings. |
| `app.py` | `LeanuxApplication(Adw.Application)`, application id `io.github.kingpinisroot.LeanuxQuickCommand` |
| `window.py` | `MainWindow(Adw.ApplicationWindow)`: 620×130, non-resizable, undecorated, installs application CSS |
| `command_view.py` | `CommandView(Gtk.Box)`: prompt (`PromptTextView`), output label, copy button, result revealer, worker thread + `_request_id` generation counter |
| `config.py` | `load_config()` → frozen `ProviderConfig` from `~/.config/leanux/config.toml` |
| `generator.py` / `provider.py` / `command.py` | Pipeline: prompt → `CommandGenerator.generate()` → `OpenAICompatibleProvider` (stdlib urllib) → `validate_response()` → `CommandResult(kind, content)` |
| `errors.py` | `LeanuxError` base; `ConfigurationError`, `ProviderError`, `CommandValidationError` |
| `bashrc.py`, `leanux.bash` | Bash integration: marked block in `~/.bashrc`, loader copy, journal/lock transaction system; readline hotkey (default `Ctrl-G`) invoking `leanux-cli` |
| `tests/` | pytest suite (12 files); GTK-based tests construct real widgets |

### 1.2 GUI lifecycle facts

**[VERIFIED]** `app.py`:

- `do_activate()` (app.py:21–27) reads `self.props.active_window`; if `None`, creates `MainWindow(self)`; then calls `window.present()`. There is no explicit instance management — `Gio.Application` default flags make the application unique per session, so a second `leanux-gui` process delivers `activate` to the primary over D-Bus and exits.
- The window object is retained by GTK via the application property (`active_window`), not by a Python attribute.

**[VERIFIED]** `window.py` / `command_view.py` — the facts this feature builds on:

- The prompt widget is `MainWindow.command_view.prompt` (a `PromptTextView`, subclass of `Gtk.TextView`, command_view.py:10–22, 47). There is no other text-entry widget.
- `CommandView` keeps `self._request_id = 0` (command_view.py:32). `_on_generate()` increments it and spawns a daemon `threading.Thread` (`_generate_worker`, command_view.py:171–175); the worker builds its own `load_config()/OpenAICompatibleProvider/CommandGenerator` chain (command_view.py:182–184) and dispatches the result via `GLib.idle_add(self._finish_generation, request_id, result, error)` (command_view.py:189–194).
- `_finish_generation` drops results whose `request_id != self._request_id` by returning `GLib.SOURCE_REMOVE` (command_view.py:196–198); on success it re-enables the prompt and calls `self.prompt.grab_focus()` (command_view.py:200–201).
- **Escape today always resets** (command_view.py:131–146): increments `_request_id`, clears `current_result`, prompt buffer, output label, copy button sensitivity, copy icon, hides the revealer, and restores `window.set_default_size(620, 130)` via `self.get_root()`. It never hides the window.
- **The key controller is attached only to the prompt** (`self.prompt.add_controller(self.key_controller)`, command_view.py:107–113). Escape only works while the prompt has focus. After the user clicks the copy button or selects text in the output label, Escape is not handled at all.
- The output label is selectable (`set_selectable(True)`, command_view.py:100), so it can hold focus.
- `_on_generate` expands the window to 620×190 during a request (command_view.py:167–169); Escape restores 620×130 (command_view.py:142–144). While a request is in flight, the output label shows the placeholder `"..."` (command_view.py:163).
- The window close button is default behavior (destroy/quit); nothing implements hide-on-close yet. Closing the last window lets `Adw.Application` terminate.

### 1.3 CLI structure and exit codes

**[VERIFIED]** `cli.py`:

- Exit-code contract (cli.py:35–40, documented in the module docstring and `--help` epilog): `0` command generated, `1` generation/validation error, `2` configuration error, `3` model clarification, `4` model declined, `130` Ctrl-C.
- Management flags `--bash-integration-path`, `--install-bashrc`, `--uninstall-bashrc` form a mutually exclusive argparse group (cli.py:163–178) plus `--bash-home`, `--bashrc`, `--config` (cli.py:156–161, 179–190).
- `_handle_bash_flags(args) -> int | None` (cli.py:194–250) runs in `main()` **before** generator construction (cli.py:286–304) — management commands therefore work **without** provider configuration. `None` means "no management flag was set".
- Output convention: management results and commands print to stdout; errors and diagnostics print to stderr with a `Fehler: …` / `Konfigurationsfehler: …` prefix; user-visible strings are **German**.
- `--uninstall-bashrc` is idempotent in its reporting: both "removed" and "nothing installed" return `EXIT_OK` (cli.py:242–248).
- `--bash-integration-path` without an existing loader file prints `Fehler: …` to stderr and returns `EXIT_ERROR` (cli.py:203–211) — the established pattern for "requested action failed".
- `leanux.bash` calls the CLI as `"$LEANUX_CLI" -- "$initial"` (leanux.bash:65) — `--` separates flags from the prompt; this must keep working.

### 1.4 Facts that constrain this feature

| # | Verified fact | Consequence for v0.2.0 |
|---|---|---|
| F1 | `pyproject.toml` declares no runtime dependencies; `gi` is a system package | The hotkey CLI flags must degrade with an explicit German diagnostic when `gi` is not importable, not crash |
| F2 | Management flags run before generator construction | `--setup-hotkey`/`--remove-hotkey`/`--hotkey-status` must follow the same pattern and must not touch `load_config()` |
| F3 | Exit codes 0/1/2/3/4/130 are documented and tested | New commands use only 0, 1, 2 (3/4/130 are generation-specific); argparse parse errors already exit 2 |
| F4 | `_request_id` + `GLib.idle_add` is the existing invalidation mechanism | Reset/hide must reuse it; no new threading primitives |
| F5 | Escape key controller lives on the prompt widget only | Reset-vs-hide policy needs a window-level decision point (Section 8.4) |
| F6 | `test_command_view.py` constructs real GTK widgets; `test_cli.py` calls `cli.main(argv, generator=FakeGenerator())` directly with `capsys` | New tests follow the same two conventions; window-level tests require a GDK display (Section 10.1) |
| F7 | `MainWindow.__init__` calls `Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), …)` (window.py:81–85) | `MainWindow` cannot be constructed headless — window lifecycle tests need a display tier |
| F8 | The repo has no GSettings/dconf code, no `.desktop`/desktop-file packaging, and no `docs/` infrastructure beyond `TECHNICAL-SECURITY.md` | Everything in Sections 3–7 is new; documentation changes are part of Phase 6 |

---

## 2. Proposed Architecture and File Changes

**Figure 1 — Proposed v0.2.0 component architecture** (embedded Mermaid, rendered inline):

```mermaid
flowchart TB
    subgraph CLI["Terminal: leanux-cli (cli.py)"]
        direction TB
        P["_parse_args(): mutually exclusive flag groups"]
        V["_validate_flag_groups(): cross-group guard, exit 1"]
        X1["German usage error to stderr,<br/>no handler executes"]
        HB["_handle_bash_flags()"]
        HH["_handle_hotkey_flags()"]
        G["build_generator(): needs provider config"]
    end

    subgraph HKM["hotkey_gsettings.py (new module)"]
        direction TB
        AV["schema_available()"]
        NORM["normalize_accelerator():<br/>Gtk.accelerator_parse()"]
        SCAN["scan_conflicts(): curated schema list,<br/>conflict / leanux / no-conflict-found / unknown"]
        RES["resolve_binding_command():<br/>shutil.which('leanux-gui')"]
        W["setup_hotkey() / remove_hotkey():<br/>ordered writes, read-back, rollback"]
        ST["get_status() / find_leanux_binding()"]
    end

    subgraph DC["dconf (user database)"]
        direction TB
        L["org.gnome.settings-daemon.plugins.media-keys:<br/>custom-keybindings (as)"]
        B["custom-keybindings/customN/:<br/>name, binding, command"]
    end

    subgraph SES["GNOME 42+ session"]
        direction TB
        GSD["gnome-settings-daemon media-keys<br/>(watches changed::custom-keybindings)"]
        APP["leanux-gui: Adw.Application,<br/>unique per session"]
        W2["MainWindow<br/>close-request handler"]
        CV["CommandView<br/>prompt focus, _request_id, GLib.idle_add"]
    end

    P --> V
    V -->|"ok"| HB
    V -->|"ok"| HH
    V -->|"violation"| X1
    HB --> G
    HH --> AV
    HH --> ST
    AV -->|"schema missing"| X2["SchemaUnavailableError<br/>exit 2"]
    AV -->|"ok"| NORM
    NORM --> SCAN
    SCAN --> W
    RES --> W
    W -->|"1. keys: name, command, binding"| B
    W -->|"2. list append (last)"| L
    L -->|"changed:: watch"| GSD
    GSD -->|"g_app_info_launch()"| APP
    APP --> W2
    W2 --> CV
```

### 2.1 Design principles

1. **One new module, thin everywhere else.** All GSettings knowledge lives in a single new module; `cli.py` and `app.py`/`window.py`/`command_view.py` receive only small, testable deltas.
2. **No GI at import time.** `hotkey_gsettings.py` resolves `Gio` and `Gtk` through lazy module accessors (`_gio()` / `_gtk()`, Section 3.1); **neither is imported at module load**. The module — and therefore `cli.py` — imports cleanly on a Python without PyGObject, and a controlled `SchemaUnavailableError` is raised only when a function actually needs GI (F1). This is the same statement as Phase 1's acceptance criterion "no GI import at module load" (Section 11) and resolves the import-strategy wording of Revision 1.
3. **The existing lifecycle stays.** `GApplication` uniqueness already provides "hotkey always presents, single instance" — `do_activate()` keeps its role; we extend presentation with focus handling, not replace it.
4. **Never write on uncertain state.** Registration is refused instead of overwriting when conflicts, incomplete scans or parse failures are detected; removal touches only entries identified as Leanux by command. No override parameter exists (Section 3.1).

### 2.2 Change table

| File | Change | Summary |
|---|---|---|
| `src/leanux/hotkey_gsettings.py` | **NEW** | Schema handling, accelerator normalization, conflict scan, `shutil.which()` command resolution, idempotent setup/remove/status |
| `src/leanux/cli.py` | modified | New mutually exclusive flag group + `_validate_flag_groups()` + `_handle_hotkey_flags()`; cross-group rejection **before either handler executes** |
| `src/leanux/app.py` | modified | `do_activate()` delegates to `MainWindow.present_for_activation()` |
| `src/leanux/window.py` | modified | `close-request` handler (hide-on-close semantics), `present_for_activation()`, one-time `notify::is-active` wiring, window-level Escape controller |
| `src/leanux/command_view.py` | modified | Escape split: reset vs hide; `has_content()`, `reset_view()`, `invalidate_request()`, `focus_prompt()` |
| `pyproject.toml` | modified | version → `0.2.0` (no new dependencies) |
| `README.md`, `docs/TECHNICAL-SECURITY.md` | modified | Hotkey feature documentation, GSettings/GSD section, conflict-detection limitations, Wayland focus note |
| `tests/test_hotkey_gsettings.py`, `tests/test_cli_hotkey.py`, `tests/test_window_activation.py`, `tests/test_command_view.py` | NEW / extended | Test matrix of Section 10 |

**[PROPOSED]** Module name `hotkey_gsettings.py` (descriptive; alternatives `gsettings_binding.py` / `hotkey.py` — see O-6).

### 2.3 Runtime version floor and API availability

**[VERIFIED]** GNOME 42 platform floor, from the official 42.x release NEWS (download.gnome.org, core/42): GLib 2.72.x (42.0 → 2.72.0, 42.3 → 2.72.3), GTK 4.6.x (42.0 → 4.6.1/4.6.2, 42.3 → 4.6.6), libadwaita 1.1.x (42.3 → 1.1.3), PyGObject 3.42.x (3.42.0–3.42.2). `pyproject.toml` declares `dependencies = []` without version bounds, so the effective minimum is the GNOME 42 desktop stack:

| Component | Minimum version | Provided by |
|---|---|---|
| GLib / Gio | 2.72 | GNOME 42 |
| GTK | 4.6 | GNOME 42 |
| libadwaita | 1.1 | GNOME 42 |
| PyGObject | 3.42 (with GTK 4 + Adw 1 typelibs) | distribution |

**[VERIFIED]** Availability at that floor of every API v0.2.0 adds:

| API | Available since | Role in v0.2.0 |
|---|---|---|
| `Gio.Settings.new_with_path()` | GLib 2.32 | relocatable binding schema (Section 4.2) |
| `Gio.SettingsSchemaSource.get_default().lookup()` | GLib 2.32 | `schema_available()` (Section 3.1) |
| `Gtk.accelerator_parse()` / `Gtk.accelerator_name()` | GTK 4.0 | accelerator normalization (Section 5.1) |
| `Gtk.Window::close-request` signal | GTK 4.0 | hide-on-close semantics (Section 8.4) |
| `Gtk.EventControllerKey` | GTK 4.0 | window-level Escape controller (Section 8.4) |
| `notify::is-active` property notification | GTK 4.0 | event-driven focus (Section 8.2) |
| `Adw.Application` / `Adw.ApplicationWindow` | libadwaita 1.0 | existing application shell (v0.1.0, unchanged) |

**Review note (Revision 2):** `gtk_window_set_hide_on_close()` was verified present in the GTK 4.0.0 sources (`gtk/gtkwindow.c`: `hide-on-close` property plus getter/setter), i.e. it is not a GTK 4.8-only API as stated in the review. The explicit `close-request` handler is nevertheless the shipped design per review decision: it is explicit, directly unit-testable (AC-06 calls the handler and asserts its `True` return), and leaves room to intercept future close paths without another API change. Nothing in this document depends on the convenience API.

---

## 3. Exact Function and Method Signatures

### 3.1 `src/leanux/hotkey_gsettings.py` (new)

```python
"""GSettings-based GNOME hotkey integration for Leanux QuickCommand.

The module imports neither Gio nor Gtk at module level: both are loaded and
cached on first need via the lazy accessors _gio()/_gtk(). The module stays
importable and testable without PyGObject (Phase-1 criterion: no GI import
at load time).
"""

DEFAULT_ACCELERATOR = "<Super><Alt>space"
DEFAULT_COMMAND_BASENAME = "leanux-gui"   # recognition + default command

SCHEMA_ID = "org.gnome.settings-daemon.plugins.media-keys.custom-keybinding"
LIST_SCHEMA_ID = "org.gnome.settings-daemon.plugins.media-keys"
LIST_KEY = "custom-keybindings"
BINDING_BASE_PATH = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/"
LEANUX_COMMAND_BASENAMES = (DEFAULT_COMMAND_BASENAME,)

CANDIDATE_SCHEMAS: tuple[str, ...]   # curated scan list, see Section 5.2


def _gio(): ...
def _gtk(): ...
# Lazy accessors: first call imports gi (and for Gtk: gi.require_version("Gtk", "4.0")),
# caches the module in a module-level attribute, and returns it.
# ImportError/ValueError → SchemaUnavailableError("GI nicht verfügbar: …").


class HotkeyError(LeanuxError): ...
class SchemaUnavailableError(HotkeyError): ...     # schema missing / GI unusable
class AcceleratorParseError(HotkeyError): ...      # accelerator string not parseable
class ShortcutConflictError(HotkeyError): ...      # refused: conflict or uncertain scan
class ExecutableNotFoundError(HotkeyError): ...    # 'leanux-gui' not resolvable via PATH
class RegistrationError(HotkeyError): ...          # write failed or read-back mismatch


@dataclass(frozen=True)
class ConflictReport:
    accelerator: str          # normalized form that was scanned
    status: str               # "conflict" | "leanux" | "no-conflict-found" | "unknown"
    source: str | None        # e.g. "org.gnome.desktop.wm.keybindings:switch-input-source"
                              #      or "custom-keybindings/custom3 (command: …)"
    detail: str | None        # human-readable explanation / reason for "unknown"


@dataclass(frozen=True)
class HotkeyStatus:
    configured: bool
    path: str | None                    # e.g. ".../custom-keybindings/custom3/"
    accelerator: str | None             # raw stored "binding" value
    normalized_accelerator: str | None  # normalized, None if unparseable
    name: str | None
    command: str | None                 # stored value (absolute path when registered by us)
    conflicts: tuple[ConflictReport, ...]


def schema_available(schema_id: str = SCHEMA_ID) -> bool
def normalize_accelerator(value: str) -> str | None
def list_binding_paths() -> list[str]
def find_leanux_binding() -> tuple[str, str] | None     # (path, raw binding) | None
def next_free_binding_path(existing: list[str]) -> str  # lowest free customN
def resolve_binding_command(command: str | None = None) -> str
def scan_conflicts(accelerator: str) -> tuple[ConflictReport, ...]
def setup_hotkey(
    accelerator: str = DEFAULT_ACCELERATOR,
    *,
    command: str | None = None,
) -> HotkeyStatus
def remove_hotkey() -> bool        # True = entry removed, False = nothing to remove
def get_status() -> HotkeyStatus
```

Contracts (all **[PROPOSED]**, built on **[VERIFIED]** GIO semantics):

- `_gio()` / `_gtk()` perform the GI import **on first call** and cache the result in module-level attributes; they never run at import time. `_gtk()` calls `gi.require_version("Gtk", "4.0")` before importing; `_gio()` imports `gi.repository.Gio` directly. On `ImportError` or `ValueError` both raise `SchemaUnavailableError` with a German diagnostic. All GIO/GTK access in the module goes through these accessors, which is also the test seam (Section 10.2).
- `schema_available()` uses `_gio().SettingsSchemaSource.get_default().lookup(schema_id, recursive=True)` and returns `False` when the lookup is `None` or when GI is not importable (it catches `SchemaUnavailableError` instead of propagating). **Rationale:** `Gio.Settings.new_with_path()` on an unknown schema id aborts the process with a GLib fatal error ("Settings schema … is not installed"); the availability check must therefore happen first, in Python, before any `Gio.Settings` construction.
- `normalize_accelerator()` wraps `_gtk().accelerator_parse()` and `Gtk.accelerator_name()`; returns `None` for unparseable strings **and for any zero keyval regardless of the modifier mask** (GTK reports modifier-only strings such as `<Super>` and the empty string as successful parses with keyval 0 and a possibly nonzero mask — verified against gtkaccelgroup.c, gtk-4-6 branch; Phase-1 review). Comparison uses the parsed `(keyval, modifier)` pair, not the string.
- `resolve_binding_command(command=None)` **[NEW per review correction 4]**: with `command=None`, resolves `DEFAULT_COMMAND_BASENAME` via `shutil.which("leanux-gui")` and returns the absolute path; an explicitly passed value is returned verbatim when it is an executable absolute path and resolved via `shutil.which()` otherwise. If resolution fails, raises `ExecutableNotFoundError` naming the basename and stating that the command was not found in `PATH` (German diagnostic). **Rationale:** gsd launches the stored command from the *GUI session* environment, whose `PATH` may differ from the terminal's (e.g. pipx/user installs); a bare `leanux-gui` would silently fail to launch. Registration therefore writes an absolute path, and an unresolvable command refuses the whole setup **before any dconf write**. The `command` parameter exists for injection/tests; no CLI flag maps to it in v0.2.0.
- `find_leanux_binding()` returns the first listed path whose `command` executable basename (after `shlex.split`) is `leanux-gui` — recognition is by **command basename**, so both absolute paths written by us and hand-written bare `leanux-gui` entries are recognized, including user-renamed or user-rebound Leanux entries. Malformed list entries are skipped, never repaired.
- `setup_hotkey()` performs: availability check → command resolution → accelerator validation → list read → existing Leanux binding check → conflict scan → ordered writes (Section 4.4) → read-back verification. Raises `ShortcutConflictError` when the aggregate scan verdict (Section 5.3) is `conflict` or `unknown`, or when the accelerator is unparseable. **There is no override**: the `force` parameter of Revision 1 is removed (review correction 8) — v0.2.0 ships no `--force` CLI option, and uncertainty or conflicts must never be overridden at the API layer behind the CLI's back.
- `remove_hotkey()` is idempotent: no listed Leanux path → `False` without touching dconf; otherwise removes the path from the list first, then resets `name`/`binding`/`command` to their schema defaults.
- All write helpers check the `bool` return of `set_string()`/`set_strv()` (PyGObject returns the `gboolean` result) and raise `RegistrationError` on `False`; `Gio.Settings.sync()` is called after the write sequence.

### 3.2 `src/leanux/cli.py` additions

```python
def _validate_flag_groups(args: argparse.Namespace) -> str | None:
    """Kreuzgruppen-Validierung; liefert Fehlermeldung oder None."""

def _handle_hotkey_flags(args: argparse.Namespace) -> int | None:
    """Führt die Hotkey-Verwaltungs-Flags aus; None = kein Flag gesetzt."""

# in _parse_args():
hotkey_group = parser.add_mutually_exclusive_group()
hotkey_group.add_argument(
    "--setup-hotkey",
    nargs="?", const=DEFAULT_ACCELERATOR, default=None, metavar="ACCELERATOR",
    help="registriert die globale Tastenkombination (Standard: %(default)s)",
)
hotkey_group.add_argument(
    "--remove-hotkey", action="store_true",
    help="entfernt die Leanux-Tastenkombination (idempotent)",
)
hotkey_group.add_argument(
    "--hotkey-status", action="store_true",
    help="zeigt Status und Konfliktprüfung der Tastenkombination",
)
```

`main()` order (**REVISED per review correction 3**): `_parse_args()` → **`_validate_flag_groups(args)`** → `_handle_bash_flags(args)` → `_handle_hotkey_flags(args)` → generator construction. The cross-group check runs **before both handlers**, so an invalid combination executes neither the Bash nor the hotkey handler and produces no side effect:

```python
# _validate_flag_groups(args):
bash_active = (
    args.bash_integration_path or args.install_bashrc or args.uninstall_bashrc
)
hotkey_active = (
    args.setup_hotkey is not None or args.remove_hotkey or args.hotkey_status
)
if bash_active and hotkey_active:
    return (
        "Fehler: Bash-Verwaltungs-Flags und Hotkey-Flags können "
        "nicht kombiniert werden."
    )
```

`main()` prints a returned message to stderr and returns `EXIT_ERROR` (1). Hotkey flags work without provider configuration (handled before generator construction, F2); `--config` is accepted and ignored by hotkey flags. Positional prompt words under management flags are ignored — the v0.1.0 precedent (`--install-bashrc extra words`) is preserved unchanged.

### 3.3 GUI method signatures

```python
# window.py
class MainWindow(Adw.ApplicationWindow):
    def __init__(self, application) -> None:
        ...  # existing construction, plus:
        self._is_active_handler_id: int | None = None
        self.connect("close-request", self._on_close_request)

    def present_for_activation(self) -> None
    def _ensure_is_active_handler(self) -> None
    def _on_is_active_changed(self, window: Gtk.Window, pspec: GObject.ParamSpec) -> None
    def _on_close_request(self, *args) -> bool   # hide(); returns True (blocks default close)
    def _focus_prompt(self) -> None
    def _on_key_pressed_window(self, controller: Gtk.EventControllerKey,
                               keyval: int, keycode: int, state: Gdk.ModifierType) -> bool

# command_view.py
class CommandView(Gtk.Box):
    def has_content(self) -> bool            # non-empty prompt text OR non-empty output text
    def focus_prompt(self) -> None           # self.prompt.grab_focus()
    def reset_view(self) -> None             # extracted v0.1.0 Escape body, unchanged behavior
    def invalidate_request(self) -> None     # self._request_id += 1
```

```python
# app.py
def do_activate(self) -> None:
    window = self.props.active_window
    if window is None:
        window = MainWindow(self)
    window.present_for_activation()
```

`_on_close_request()` uses a permissive `*args` signature (GTK passes the window as first argument); the `bool` return is the documented `close-request` contract — `True` stops the default destroy (Section 2.3: signal available since GTK 4.0).

---

## 4. GSettings Schema and Path Handling

### 4.1 Verified schema facts (gnome-settings-daemon 42.1, confirmed unchanged in 44.1)

**[VERIFIED]** from `data/org.gnome.settings-daemon.plugins.media-keys.gschema.xml.in`:

- The **list** key `custom-keybindings` (type `as`, default `[]`) lives on the fixed schema `org.gnome.settings-daemon.plugins.media-keys` (path `/org/gnome/settings-daemon/plugins/media-keys/`).
- The **per-binding** schema `org.gnome.settings-daemon.plugins.media-keys.custom-keybinding` is **relocatable** (no fixed path) with exactly three string keys: `name`, `binding`, `command`.
- gsd media-keys connects to `changed::custom-keybindings` (gsd-media-keys-manager.c:2852) and re-reads bindings on change — registrations apply **immediately, without re-login**.
- Custom bindings are launched via `g_app_info_launch()` with a `GdkAppLaunchContext` carrying the key-press timestamp (gsd-media-keys-manager.c, `launch_app`/`execute`) — i.e. with a startup-notification/XDG-activation context.

### 4.2 Access pattern

**[PROPOSED]** — relocatable schemas require an explicit path at construction:

```python
def _list_settings() -> Gio.Settings:
    return _gio().Settings.new(LIST_SCHEMA_ID)             # fixed schema → new()

def _binding_settings(path: str) -> Gio.Settings:
    return _gio().Settings.new_with_path(SCHEMA_ID, path)  # relocatable → new_with_path()
```

- Binding paths follow `/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/custom<N>/` — **trailing slash required**.
- **[CORRECTED — Phase 2 review]** the prefix is an *allocation* convention only, not a daemon requirement: `init_kbd()` reads **every** entry from `custom-keybindings` and passes each path directly to `media_key_new_for_path()`, which calls `g_settings_new_with_path(CUSTOM_BINDING_SCHEMA, path)` with the **supplied** path (verified, `gsd-media-keys-manager.c`). Leanux *writes* canonical `customN` paths (Section 4.3), but *scanning and Leanux-binding recognition accept every syntactically valid GSettings path* found in the list — including external paths outside the canonical prefix. Syntax is validated in Python before any `Gio.Settings.new_with_path()` call (absolute, trailing `/`, no `//` — the constructor's preconditions); exact canonical `customN` matching is used exclusively for slot allocation.
- **[CORRECTED — corrective review]** the constructor's preconditions impose **no minimum length**: GLib's own `path_is_valid()` (verified against glib 2.72.0 `gio/gsettings.c` — starts with `/`, ends with `/`, contains no `//`) accepts the root path `/`, and so does `g_settings_new_with_path()`. The earlier "at least `/x/`" reading was wrong and is dropped: scanning and recognition accept the root path like any other valid listed path, while genuinely invalid entries (non-absolute, missing trailing `/`, `//`, non-string) are still rejected before Gio.
- `new_full()` is not needed; `new_with_path()` is the documented constructor for relocatable schemas and is sufficient here.
- Every access path starts with `schema_available()` (Section 3.1) to avoid the GLib fatal abort on unknown schema ids.

### 4.3 Path allocation

**[PROPOSED]** `next_free_binding_path()`: parse all existing list entries as `custom<N>`, take the lowest non-negative integer not present (`custom0`, `custom1`, …). This coexists with GNOME Settings' own entries, which use the same convention. Non-numeric or foreign entries are left untouched and skipped by the allocator. Empty/`None` values inside the `as` list are ignored (GSList entries can be empty strings on some systems; they are never removed by us).

### 4.4 Write ordering and atomicity

dconf writes are per-key atomic but multi-key changes are not transactional. **[PROPOSED]** ordering minimizes windows of inconsistent state and never produces a *broken* binding:

- **Setup** (in this order, each step checked):
  1. `settings.set_string("name", BINDING_NAME)` — return value checked
  2. `settings.set_string("command", command)` — the **resolved absolute path** from `resolve_binding_command()` (Section 3.1); return value checked
  3. `settings.set_string("binding", accelerator)` — return value checked
  4. append path to list, `set_strv(LIST_KEY, new_list)` — return value checked
  5. read-back verification of all four values; mismatch → `RegistrationError` + best-effort rollback (remove path from list, reset keys)

  Rationale: a listed path with unset command is ignored by gsd; writing binding keys *before* the list entry means gsd never sees a half-configured entry. A registration whose list step fails leaves orphan keys but **no** active binding; the rollback removes the keys.
- **Removal**: remove from list first, then `g_settings_reset()` the three keys. After removing from the list, gsd no longer reacts to the entry even before the keys reset.
- `Gio.Settings.sync()` after each write sequence.

### 4.5 Idempotency

| Operation | State | Result |
|---|---|---|
| setup | no Leanux binding, accelerator free | creates entry (any free slot) |
| setup | Leanux binding exists, same accelerator | no-op, returns current status |
| setup | Leanux binding exists, different accelerator | reconfigures **in place** (updates `binding` value, keeps path) — O-4 |
| setup | accelerator taken by non-Leanux binding | refuses, raises `ShortcutConflictError`, writes nothing |
| setup | scan incomplete (`unknown`) or executable unresolvable | refuses, writes nothing (no override exists) |
| remove | Leanux binding exists | removes entry, resets keys → `True` |
| remove | no Leanux binding | no-op → `False` |

Remediating a conflict is a user decision performed outside the tool (choose another accelerator, or remove the conflicting binding in GNOME Settings). A future override must first be introduced as an explicitly designed CLI option (O-1); it does not exist in v0.2.0.

---

## 5. Shortcut Conflict Detection Strategy and Limitations

### 5.1 Normalization

**[VERIFIED]** `Gtk.accelerator_parse()` exists in GTK4, returns a success `gboolean`, sets keyval/mods to 0 on failure, accepts `<Shift>`/`<Shft>`, `<Ctrl>`/`<Ctl>`, `<Control>`, `<Alt>`, `<Meta>`, `<Super>`, `<Hyper>` and maps `<Primary>` to Control (gtkaccelgroup.c, GTK 4 gtk-4-6 branch). **[VERIFIED — Phase 1 review]** GTK's parser consumes known modifier tags even when no key follows: a modifier-only string such as `<Super>` parses *successfully* as `(True, keyval=0, mods != 0)` — as does the empty string (`(True, 0, 0)`). Normalization therefore rejects **any zero keyval regardless of the modifier mask**: a modifier-only accelerator is not a usable binding and can never normalize into a valid form. **[PROPOSED]** equality is `(keyval, mods)` equality after parsing both sides with `Gtk.accelerator_name()` for display. This absorbs spelling variants (`<Ctrl>` vs `<Control>`, `<Super><Alt>space` vs `<Alt><Super>space`) but not keysym aliases that parse to different keyvals. Note the canonical spelling is defined by `Gtk.accelerator_name()`'s fixed modifier order (**Shift, Control, Alt, Meta, Super, Hyper** — verified, gtkaccelgroup.c `mask_text[]`), so the normalized form of `<Super><Alt>space` is `<Alt><Super>space` — equality is decided on the parsed `(keyval, mods)` pair, never on the string.

### 5.2 Scan set

**[VERIFIED]** Binding values in GNOME 42 schemas are typed either `as` (string arrays — e.g. **all** keys of `org.gnome.desktop.wm.keybindings`) or `s` (strings — e.g. media-keys bindings, `org.gnome.mutter` `overlay-key`). Key names are *not* reliably greppable by "binding" (wm-keybindings keys are named `close`, `switch-input-source`, …), so the scanner iterates **all keys of a curated schema list**, not name-filtered keys:

- `org.gnome.desktop.wm.keybindings` (all keys, `as`)
- `org.gnome.mutter.keybindings`; `org.gnome.mutter` (`overlay-key`)
- `org.gnome.shell.keybindings`
- `org.gnome.settings-daemon.plugins.media-keys` (string keys; the `custom-keybindings` list key itself skipped)
- every listed `custom-keybinding` path (`binding` values) — every **syntactically valid** listed path is scanned, including external paths outside the canonical prefix, which gsd honors equally (Phase-2 review correction; Section 4.2); syntactically invalid entries are rejected before `Gio.Settings.new_with_path()`
- `CANDIDATE_SCHEMAS` is a module constant, documented and easy to extend. **Every schema in the curated list is expected to exist on a GNOME 42+ session. A missing schema is not skipped silently** (Revision 1 wording): it produces an `unknown` report whose `detail` names the schema id (Section 5.3), because its absence makes the scan incomplete — review correction 6. On a complete GNOME 42 desktop this is the abnormal case (broken/partial installation) and setup refuses until the environment is consistent.

### 5.3 Result semantics — never claim "free"

`ConflictReport.status` is deliberately four-valued:

| status | meaning |
|---|---|
| `conflict` | normalized equality found in a scanned schema/key |
| `leanux` | the matching entry is the Leanux binding itself |
| `no-conflict-found` | no match among the effective values returned by GSettings for the curated set — **backend health and silent fallback are not verified** |
| `unknown` | scan could not run completely: missing curated schema, `Gio`/`Gtk` unavailable, unparseable returned binding value (backend read health is not observable) |

`scan_conflicts(accelerator)` returns a **non-empty** tuple:

- every matching effective binding produces one report: `conflict` with `source` naming `schema:key` or a custom-path label, or `leanux` for a recognized Leanux command. Canonical paths use `custom-keybindings/customN`; external paths use `custom-keybindings/` plus the stored path with leading/trailing slashes stripped (e.g. `/org/foo/leanux/` becomes `custom-keybindings/org/foo/leanux`); `/` becomes `custom-keybindings/`. Nonempty commands append ` (command: …)`.
- every observably unevaluable surface produces an `unknown` report: missing curated schema, unavailable Gio/Gtk, or an unparseable returned binding. **[CORRECTED — API contract review]** The schema-source lookup, settings constructors, key enumeration and getters used here expose no recoverable `GError` channel. The scanner does not catch hypothetical `GLib.Error` read failures; Python errors propagate. `get_value()` returns effective values and substitutes schema defaults when no usable backend value is available; string getters inherit that behavior. A backend failure that becomes an unavailable value cannot be distinguished from an ordinary default through these APIs.
- only when there are zero matches among returned effective values **and** zero observable `unknown` reports does the tuple contain exactly one summary report with status `no-conflict-found` (`source=None`, `detail` naming the scanned set).

**Aggregate verdict** (used by `setup_hotkey()` and the CLI), in precedence order: `conflict` if any report has it, else `unknown` if any, else `leanux` if any, else `no-conflict-found`. **[CORRECTED — Phase 2 review]** the complete set of status values is validated before precedence is applied: a status outside the four spec values raises `ValueError` regardless of the other entries (programming error — a bogus report must never hide behind a higher-precedence valid one). **[CORRECTED — corrective review]** type and membership are validated per report *before* any set of statuses is built, so non-string and unhashable invalid statuses also raise `ValueError`, never `TypeError`.

`setup_hotkey()` refuses on aggregate `conflict`; it also refuses on aggregate `unknown` — **uncertainty must not silently produce a possibly broken setup** (review correction 6), and incompleteness must not masquerade as `no-conflict-found`. It proceeds on `leanux` (in-place reconfigure, O-4) and `no-conflict-found`. No override parameter exists (Section 3.1).

### 5.4 Verified stock GNOME 42 collisions and the approved default candidate

**[VERIFIED]** (gsettings-desktop-schemas 42.0 release tarball, `schemas/org.gnome.desktop.wm.keybindings.gschema.xml`):

- `switch-input-source` defaults to `['<Super>space', 'XF86Keyboard']`
- `switch-input-source-backward` defaults to `['<Shift><Super>space', '<Shift>XF86Keyboard']`

**[PROPOSED]** the approved default candidate is `<Super><Alt>space`. It matches no stock GNOME 42 default in the curated scan set: it differs from `switch-input-source` (`<Super>space`), `switch-input-source-backward` (`<Shift><Super>space`) and `activate-window-menu` (`<Alt>space`) in its modifier set (`<Super>` and `<Alt>` together), so `--setup-hotkey` without an explicit accelerator registers on a stock, unmodified GNOME 42 session. This never removes the obligation to scan: the default is a *proposed candidate*, conflict detection is mandatory, and availability is **never assumed** — a user-modified binding still produces a `conflict`, a missing curated schema still produces `unknown` and refuses registration (Section 5.3). Revision history: Revision 1 proposed `<Super>space` (collides with `switch-input-source`); Revision 2 provisionally proposed `<Super><Shift>space` (collides with `switch-input-source-backward`); the final approval set `<Super><Alt>space` precisely because no stock default carries it. The refusal message still suggests concrete alternatives (e.g. `leanux-cli --setup-hotkey '<Super>k'`). O-1 records this as closed by the approval.

### 5.5 Explicit limitations (documented in `--help` and README)

1. **Compositor-internal and non-GSettings grabs cannot be seen.** GNOME Shell has hard-coded bindings, and third-party tools (e.g. via X11 grabs or compositor extensions on Wayland) are invisible to GSettings.
2. **The curated schema list is version-dependent.** Schemas move/appear between GNOME releases; an unlisted schema containing the same accelerator remains invisible — a documented platform limit of the `no-conflict-found` verdict, which is always reported with the qualified "best effort, not a guarantee" wording (Section 6.2). A schema that is *listed* but missing is reported `unknown` and refuses setup (Section 5.3), so incompleteness cannot masquerade as a clean scan.
3. **Keyval aliases and layout-dependent keys** (`KP_Space` vs `space`, physical-key differences between layouts) parse to different keyvals; equivalence beyond exact keyval equality is not detected.
4. **Unparseable returned binding values** produce per-key `unknown` details. Parseable zero-keyval values (empty or modifier-only) cannot collide and are skipped.
5. **Backend health is not observable through these getters.** Missing/unusable backend values fall back to schema defaults without an error indicator. `no-conflict-found` describes returned effective values only; it does not certify access to all stored overrides or that the scanner and GNOME consume the same backend. Comparing defaults, checking writability, or probing the session bus does not establish read health.
6. **No API exists in GNOME to ask "is this accelerator in use?"** — everything above is best-effort reconstruction from effective GSettings values. This is a hard platform limit and is stated as such in user-facing messages.

---

## 6. CLI Behavior, Output and Exit Codes

### 6.1 Grammar and precedence

- `--setup-hotkey [<ACCELERATOR>]` (nargs `?`, const = `DEFAULT_ACCELERATOR` = `<Super><Alt>space`), `--remove-hotkey`, `--hotkey-status` form one mutually exclusive argparse group, mirroring the bash group (F2, cli.py:163–178).
- **Cross-group validation runs first.** Combining a hotkey flag with a bash management flag cannot be expressed by argparse; `_validate_flag_groups()` runs in `main()` immediately after parsing and **before `_handle_bash_flags` and `_handle_hotkey_flags`** (review correction 3). On violation it prints the German usage error to stderr and returns `EXIT_ERROR` (1) — **neither handler executes and no dconf/bashrc side effect occurs**.
- Hotkey flags work without provider configuration (handled before generator construction, F2). `--config` is accepted and ignored.
- Accelerator values are GTK accelerator strings exactly as GNOME stores them, e.g. `<Super>k`, `<Alt>F3`.

### 6.2 Output specification (German, matching repo style)

| Command | Outcome | stdout | stderr | Exit |
|---|---|---|---|---|
| `--setup-hotkey` | registered | `Tastenkombination registriert: <Super>k → /usr/local/bin/leanux-gui (custom3).` + hint `Wirksam sofort; kein Neustart erforderlich.` | – | `0` |
| `--setup-hotkey` | Leanux binding reconfigured in place | `Tastenkombination aktualisiert: <Super>k (custom3).` | – | `0` |
| `--setup-hotkey` | conflict (accelerator already taken — e.g. a user-requested `<Super><Shift>space` on stock GNOME 42; the approved default is conflict-free on stock defaults but still scanned) | – | `Fehler: Tastenkombination '<Super><Shift>space' ist bereits belegt: org.gnome.desktop.wm.keybindings:switch-input-source-backward.` + `Andere Kombination wählen, z. B.: leanux-cli --setup-hotkey '<Super>k'` | `1` |
| `--setup-hotkey` | uncertain scan / parse error / write failure | – | `Fehler: …` with `ConflictReport.detail` or exception message | `1` |
| `--setup-hotkey` | `leanux-gui` not resolvable (`shutil.which()` fails) | – | `Konfigurationsfehler: Befehl 'leanux-gui' wurde im PATH nicht gefunden. Installation prüfen (z. B. 'pipx ensurepath') oder expliziten Pfad angeben.` | `2` |
| `--setup-hotkey` / `--hotkey-status` | schema missing or `gi` not importable (backend read health is not detectable) | – | `Konfigurationsfehler: …` + hint | `2` |
| `--remove-hotkey` | removed | `Tastenkombination entfernt: custom3.` | – | `0` |
| `--remove-hotkey` | nothing found | `Keine Leanux-Tastenkombination registriert; nichts geändert.` | – | `0` (mirrors `--uninstall-bashrc`, cli.py:242–248) |
| `--hotkey-status` | configured | `Hotkey: <Super>k` + `Pfad: …/custom3/` + `Befehl: /usr/local/bin/leanux-gui` + `Konfliktprüfung: keine Kollision gefunden (best effort).` | – | `0` |
| `--hotkey-status` | not configured | `Keine Leanux-Tastenkombination registriert.` | – | `0` — **review correction 9**: a status query that successfully answers "not configured" is a successful query; absence of a binding is a valid, expected state, so the message goes to stdout and scripts can rely on "exit 0 = query answered, exit ≠ 0 = query failed" |

The status verdict for a configured binding uses the exact qualified wording `keine Kollision gefunden (best effort)` — never a bare "free" (CF-06).

**[PROPOSED]** Exit-code mapping summary: `0` = requested state reached or a completed query (including the not-configured answer); `1` = refused/failed action (conflict, uncertainty, parse, write, cross-group misuse); `2` = desktop/GSettings environment unusable (missing schema, missing `gi`/dconf, unresolvable own executable). Codes 3/4/130 do not apply to management commands.

### 6.3 Preserved behavior

Existing flags, `--` prompt separator, interactive mode, one-shot mode, and all exit codes keep byte-identical behavior (regression tests R-1…R-8, Section 10).

---

## 7. Error Handling and Recovery

**[PROPOSED]** Error taxonomy — all new exceptions subclass the existing `LeanuxError` (errors.py:1–3):

| Exception | Trigger | CLI mapping |
|---|---|---|
| `SchemaUnavailableError` | schema lookup `None`; GI/Gio import failure (raised by the lazy accessors) | `EXIT_CONFIG` (2) |
| `ExecutableNotFoundError` | `shutil.which()` cannot resolve the binding command | `EXIT_CONFIG` (2) |
| `AcceleratorParseError` | user accelerator unparseable | `EXIT_ERROR` (1) |
| `ShortcutConflictError` | aggregate scan verdict `conflict` or `unknown` (no override exists) | `EXIT_ERROR` (1) |
| `RegistrationError` | setter returned `False`, read-back mismatch, rollback failure | `EXIT_ERROR` (1) |
| Python programming errors | propagate; these non-throwing GSettings APIs have no recoverable `GLib.Error` read contract | not a scanner `unknown` |

`ExecutableNotFoundError` maps to `EXIT_CONFIG` (2) rather than `EXIT_ERROR` (1): like a missing schema or unusable dconf it is an environment/installation condition outside the user's command input — the tool cannot perform the operation in this environment — whereas 1 is reserved for refused or failed *actions* with a well-formed request.

Diagnostics always name the failing artifact (schema id, key, path, stored value, executable) and a concrete next step. Recovery rules:

1. **No partial registration visible to gsd** (write ordering, Section 4.4): the list entry — the only thing gsd watches — is written last, after all three keys verify.
2. **Rollback on failed setup**: if list append or read-back fails, remove the path from the list and reset the three keys; a rollback failure is reported with both the original error and the rollback error, never silently swallowed (mirrors the bashrc journal philosophy in `docs/TECHNICAL-SECURITY.md`).
3. **Idempotent retries are always safe**: setup and remove converge to the target state regardless of how often they run or where they previously failed.
4. **No writes on uncertainty**: `unknown` conflict status, unparseable accelerator or unresolvable executable refuse the operation; dconf is only touched with a verified target state.

---

## 8. GTK Activation, Focus and Window Lifecycle Design

**Figure 2 — Hotkey activation, window presentation and focus lifecycle** (embedded Mermaid, rendered inline):

```mermaid
flowchart TD
    HK["Hotkey pressed<br/>gsd launches the binding command"] --> Q1{"leanux-gui<br/>already running?"}
    Q1 -->|"no: first launch<br/>(gsd launch context carries the timestamp)"| P0["Primary process starts<br/>main() → app.run()"]
    Q1 -->|"yes: path A<br/>D-Bus activate handover"| P1
    P0 --> P1["do_activate()"]
    P1 --> Q2{"props.active_window<br/>is None?"}
    Q2 -->|"yes"| P2["MainWindow(application)<br/>close-request handler connected"]
    Q2 -->|"no"| P3
    P2 --> P3["present_for_activation()"]
    P3 --> Q3{"window<br/>is_active?"}
    Q3 -->|"yes"| P4["focus prompt directly<br/>(signal would not re-fire)"]
    Q3 -->|"no"| P5["present()<br/>one-time notify::is-active handler armed"]
    P5 -->|"is-active → True"| P4
    P5 -.->|"compositor declines focus (Wayland):<br/>'window is ready' notification"| P6["Window shown, focus deferred;<br/>retried on next is-active transition"]
    P4 --> DONE["Window visible, prompt focused"]
    CLOSE["Close button / Alt+F4<br/>emits close-request"] --> CR["_on_close_request(): hide(), return True<br/>app stays alive, content preserved,<br/>no request invalidation"]
    ESC["Escape<br/>(window-level key controller)"] --> Q4{"has_content()?"}
    Q4 -->|"yes"| RST["reset_view(): v0.1.0 reset behavior verbatim,<br/>_request_id += 1, stays visible at 620×130"]
    Q4 -->|"no: everything empty"| HID["invalidate_request(),<br/>window.hide(), app stays alive"]
```

### 8.1 Activation flow

**[PROPOSED]** on top of **[VERIFIED]** GApplication uniqueness (Section 1.2): the hotkey command is the resolved `leanux-gui` path. Each press either starts the primary (path B) or delivers `activate` to the running primary (path A); in both cases `do_activate()` runs and must end in a presented window. This is why **global hotkey always presents** and **repeated presses never hide**: `present()` raises/unminimizes an existing window and has no hide path.

### 8.2 Event-driven focus (no timeouts)

```python
def present_for_activation(self) -> None:
    self._ensure_is_active_handler()
    if self.props.is_active:          # already-active case: signal will not re-fire
        self._focus_prompt()
    self.present()                    # not-active case: handler fires on activation

def _ensure_is_active_handler(self) -> None:
    if self._is_active_handler_id is None:
        self._is_active_handler_id = self.connect("notify::is-active",
                                                  self._on_is_active_changed)

def _on_is_active_changed(self, window, pspec) -> None:
    if window.props.is_active:
        self._focus_prompt()          # command_view.prompt.grab_focus()
```

- The handler is connected **once** for the window's lifetime (guard flag), so repeated activations cannot stack handlers.
- The **already-active case** is handled by the pre-check: when the hotkey is pressed while the window is already focused, `notify::is-active` does not emit again, so the focus handler is invoked directly before `present()`.
- `notify::is-active` transitions to `False` on hide; the handler only acts on `True`, so hiding never triggers spurious focus work.
- **No timeouts, no polling** — focus follows the window's actual activation state.
- Focus target is the existing `command_view.prompt` (F4); no new widgets are introduced.

### 8.3 Wayland focus-stealing restrictions — accepted behavior

**[VERIFIED]** gsd launches the binding command with a proper launch context (timestamp, activation context, Section 4.1), so the *first* launch of the session receives a legitimate activation token. **[VERIFIED platform limit]** on Wayland the compositor, not the application, decides focus; a D-Bus `activate` handover (path A) carries no public timestamp API in GApplication, and `Gtk.Window.present_with_time()` is deprecated since GTK 4.14 while plain `present()` remains correct across our 4.6+ baseline. **Consequence [PROPOSED]:** the design requests focus but never assumes it; if the compositor declines, GNOME Shell shows a "window is ready" notification and the UI remains correct (prompt focus is retried by the next natural `is-active` transition). The specification explicitly **does not promise guaranteed focus takeover**.

### 8.4 Escape policy, close handling and key-controller scope

**[PROPOSED]** — motivated by F5 (controller attached to the prompt only; Escape dead when focus is in the output label or copy button):

- A second `Gtk.EventControllerKey` is added at window level (`MainWindow`), handling **Escape only**; the prompt-level controller keeps `Enter`/`KP_Enter` and stops handling Escape. GTK propagates unhandled keys from child to window, so exactly one Escape handler runs in either focus situation.
- Policy (behavior contract):

| State | Escape action |
|---|---|
| prompt or output non-empty (`has_content()` → True) | `reset_view()`: v0.1.0 reset behavior preserved verbatim — clear prompt, output, `current_result`; disable copy button; reset copy icon; hide revealer; restore 620×130; re-enable prompt; increment `_request_id` (command_view.py:131–146) |
| everything empty | `invalidate_request()` (increments `_request_id`), then `window.hide()` — the application stays alive |

- **Window close [REVISED per review correction 1]:** `MainWindow.__init__` connects the `close-request` signal (available since GTK 4.0, Section 2.3):

```python
def _on_close_request(self, *args) -> bool:
    self.hide()
    return True    # blocks the default destroy; application stays alive
```

  Closing the window (button or Alt+F4) therefore **hides** it; `Adw.Application` keeps running, and the next hotkey press returns through the normal activation path. `set_hide_on_close()` is not used — per review, the explicit handler is the design: it is self-documenting, directly unit-testable (AC-06 asserts the `True` return and the hidden state), and extensible to future close interception. The application lifecycle (F2/F4: no `hold()`, no quit-on-window changes) is preserved. Close **does not invalidate** `_request_id` — see Section 9.6.
- **Alternative considered and rejected:** leaving Escape on the prompt controller and documenting the dead-focus gap — rejected because hide-on-Escape is a primary interaction of this feature and must work regardless of which widget holds focus.

### 8.5 Visibility invariants

| Trigger | Visible result |
|---|---|
| Hotkey while window hidden | window shown, prompt focused |
| Hotkey while window visible, unfocused | raised/unminimized, prompt focused (or compositor defers — 8.3) |
| Hotkey while window visible, focused | no state change beyond a redundant `present()` |
| Close button / Alt+F4 (`close-request`) | hidden, app alive, view content preserved |
| Escape with content | reset to initial 620×130 state |
| Escape empty | hidden, app alive |

---

## 9. Worker Invalidation and Concurrency

**[PROPOSED]** on top of the verified mechanism (F4):

1. **Invalidation points** — `_request_id` is incremented in exactly three places: `_on_generate()` (existing), `reset_view()` (extracted from existing Escape handling), and the new Escape-empty hide branch (`invalidate_request()`).
2. **Stale results cannot reach the UI**: every worker dispatches through `GLib.idle_add(self._finish_generation, request_id, …)`; `_finish_generation` returns `GLib.SOURCE_REMOVE` on `request_id != self._request_id` (verified, command_view.py:196–198). A worker finishing after reset/Escape-hide is therefore dropped; this also covers the window-hidden case.
3. **UI-control consistency invariant**: after any invalidation, the observable state must be exactly the initial state — prompt sensitive, prompt buffer empty, output empty, `copy_button` insensitive, revealer hidden, `current_result is None`, copy icon reset, window 620×130. `reset_view()` enforces all of it; `invalidate_request()` is only reachable via the Escape-empty branch in the already-clean state (a request in flight implies the output placeholder `"..."`, which is non-empty and thus routes to `reset_view()`).
4. **Thread model unchanged**: one daemon thread per request, UI updates only via `GLib.idle_add` on the main loop, no locks, no shared mutable state beyond `_request_id` (read by the UI thread only, inside handlers dispatched on the main loop). The worker's own `load_config()/OpenAICompatibleProvider/CommandGenerator` construction stays per-request (verified, command_view.py:182–184) and is out of scope for v0.2.0.
5. **Copy-timeout edge case**: `reset_view()` must also cancel a pending `GLib.timeout_add` copy-icon reset (`_copy_timeout_id`) exactly as the current Escape path does — carried over verbatim into the extracted method.
6. **Close-request is deliberately not an invalidation point.** Closing the window preserves the view state (prompt/output/revealer stay as they are), so an in-flight worker is *not* stale: its result still belongs to the live view and lands on the hidden window through the existing `GLib.idle_add` dispatch; `grab_focus()` on a hidden window is inert, and the next hotkey press re-presents the window with the completed result. If the user cancels instead (Escape with content), `reset_view()` invalidates and the late result is dropped (point 2). The "exactly three invalidation points" invariant (point 1) therefore holds, and AC-08 pins this behavior.

---

## 10. Test Matrix

### 10.1 Test environment

**[VERIFIED]** The suite runs under pytest with `pythonpath = ["src"]` (pyproject.toml); `test_command_view.py` constructs real GTK widgets, so the project's test environment already provides GTK 4/Adw via GI. **[PROPOSED]** tiers:

- **Unit (no display, no dconf):** CLI tests via `cli.main(argv, generator=…)` + `capsys`; GSettings tests via injected fakes (Section 10.2); view logic via direct handler calls (`view._on_key_pressed(None, Gdk.KEY_Escape, 0, Gdk.ModifierType(0))`, existing pattern).
- **Display-required:** `MainWindow` construction needs a GDK display (F7 — CSS provider needs `Gdk.Display.get_default()`). `tests/test_window_activation.py` is guarded by `pytest.mark.skipif(Gdk.Display.get_default() is None, …)` and `present()` is monkeypatched to record calls instead of mapping a real toplevel.

### 10.2 GSettings mock strategy (lazy-import aware)

**[PROPOSED]** `hotkey_gsettings` reaches all GIO/GTK entry points through the lazy accessors `_gio()` / `_gtk()` (Section 2.1); there is **no module-level GI import**. Tests monkeypatch the accessors wholesale — `monkeypatch.setattr(hotkey_gsettings, "_gio", lambda: FakeGio())` — matching the existing `monkeypatch.setattr(command_view.GLib, "idle_add", …)` convention (test_command_view.py:161–165). Fakes implement the used surface only: `SettingsSchemaSource.get_default().lookup(id, recursive)`, `Settings.new(id)`, `Settings.new_with_path(id, path)`, `get_strv/get_string/get_value`, `set_strv/set_string` (returning `True`/`False`), `list_keys`, `reset`, `sync`. A dict-backed fake dconf validates ordering and read-back logic deterministically.

Import-failure paths are simulated without uninstalling GI: `monkeypatch.setattr(sys, "modules", {**sys.modules, "gi": None})` makes `import gi` raise `ImportError` inside the accessors (GS-01, CLI-06); equivalently an accessor itself can be patched to raise `SchemaUnavailableError`. GS-01 additionally asserts the module imports cleanly under that patch — pinning the Phase-1 criterion "no GI import at module load".

### 10.3 Concrete test cases

**A. CLI — `tests/test_cli_hotkey.py`**

| ID | Case | Assertion focus |
|---|---|---|
| CLI-01 | `--setup-hotkey '<Super>k'` success | exit 0; stdout contains `registriert`, the accelerator and the **resolved absolute command path**; stderr empty |
| CLI-02 | `--setup-hotkey` without value | uses `DEFAULT_ACCELERATOR` (`<Super><Alt>space`) |
| CLI-03 | `--setup-hotkey` on conflict | exit 1; stderr names source schema:key; **no write calls** on fake dconf |
| CLI-04 | `--setup-hotkey` with unparseable accelerator | exit 1; stderr names the invalid value |
| CLI-05 | `--setup-hotkey` with `unknown` aggregate verdict | exit 1, stderr explains the uncertainty (no override exists) |
| CLI-06 | `gi` import fails | exit 2; German `Konfigurationsfehler` message, no traceback |
| CLI-07 | `--remove-hotkey` with existing binding | exit 0; list and keys reset on fake dconf |
| CLI-08 | `--remove-hotkey` without binding | exit 0; `nichts geändert` on stdout; zero write calls |
| CLI-09 | `--hotkey-status` configured | exit 0; prints path, accelerator, command, scan verdict |
| CLI-10 | `--hotkey-status` not configured | **exit 0**; `Keine Leanux-Tastenkombination registriert.` on **stdout** (review correction 9) |
| CLI-11 | `--hotkey-status` schema missing | exit 2 |
| CLI-12 | mutual exclusivity inside group | argparse error (exit 2) for `--setup-hotkey --remove-hotkey` |
| CLI-13 | cross-group combination `--install-bashrc --setup-hotkey` | exit 1 usage error **before either handler runs**: bashrc untouched, zero dconf writes |
| CLI-14 | hotkey flags never construct a provider | generator hook not invoked (no config file needed) |
| CLI-15 | `shutil.which("leanux-gui")` returns `None` | exit 2 `Konfigurationsfehler`; zero writes (CLI test patches `hotkey_gsettings.shutil.which`) |

**B. GSettings core — `tests/test_hotkey_gsettings.py` (fakes)**

| ID | Case | Assertion focus |
|---|---|---|
| GS-01 | `schema_available()` True / False / `Gio` unimportable; module import without `gi` | no exception, correct bool; module imports cleanly with `sys.modules["gi"] = None` |
| GS-02 | `normalize_accelerator('<Super><Alt>space')` | stable canonical form (idempotent re-normalization); `'<Ctrl>a' == '<Control>a'` and `'<Super><Alt>space' == '<Alt><Super>space'` order-insensitive equivalence — the canonical spelling follows the fixed `Gtk.accelerator_name()` modifier order (Section 5.1) |
| GS-03 | `normalize_accelerator()` rejects unparseable and modifier-only strings | returns `None` for `<Super>notakey`, `''`, `<Unbekannt>a` — and for the modifier-only vectors `<Super>`, `<Control>`, `<Super><Alt>` (GTK parses these *successfully* with keyval 0 and a nonzero mask; a zero keyval is rejected regardless of the modifier mask — Section 5.1, Phase-1 review) |
| GS-04 | `new_with_path` path format | trailing slash, correct base path, `customN` suffix |
| GS-05 | `next_free_binding_path(['custom0','custom2'])` | → `custom1`; empty list → `custom0` |
| GS-06 | setup write ordering | name/command/**resolved-path command**/binding set **before** list append (recorded call order) |
| GS-07 | setter returns `False` | `RegistrationError`; list unchanged; rollback removes keys |
| GS-08 | read-back mismatch | `RegistrationError`; rollback executed |
| GS-09 | list append failure | keys rolled back; `RegistrationError` with both errors |
| GS-10 | remove resets three keys and list | path removed from list; keys reset; `True` |
| GS-11 | remove with no Leanux entry | `False`; zero writes (foreign entries untouched) |
| GS-12 | `find_leanux_binding` matches by command basename | recognizes absolute-path and bare-name entries despite changed name/binding; skips malformed entries |
| GS-13 | `resolve_binding_command()` | `which` hit → absolute path written; `which` miss → `ExecutableNotFoundError`, zero writes; explicit command honored verbatim |

**C. Conflict and uncertainty — same file**

| ID | Case | Assertion focus |
|---|---|---|
| CF-01 | `scan_conflicts('<Super>space')` against fake wm.keybindings default | status `conflict`, source `…:switch-input-source` (scanner vector) |
| CF-02 | scan across `as` and `s` typed keys | both value shapes produce matches |
| CF-03 | matching entry is the Leanux binding | status `leanux`; setup proceeds (in-place update) |
| CF-04 | unparseable stored binding value | per-key `unknown` detail, scan continues |
| CF-05 | Gtk import fails during scan | status `unknown`; setup refuses |
| CF-06 | `no-conflict-found` is not reported as "free" | CLI status output uses the exact qualified wording |
| CF-07 | `<Alt>space` against default `activate-window-menu` | status `conflict` |
| CF-08 | curated schema missing from fake schema source | `unknown` report whose `detail` names the schema id; **aggregate verdict `unknown`, not `no-conflict-found`**; setup refuses with zero writes |
| CF-09 | default candidate `<Super><Alt>space` against fake stock-42 defaults; user-requested `<Super><Shift>space` against the same defaults | default candidate → exactly one `no-conflict-found` report; user-requested vector → `conflict` naming `…:switch-input-source-backward` — the default is scanned like any other accelerator (availability never assumed) |

**D. Idempotency — same file**

| ID | Case | Assertion focus |
|---|---|---|
| ID-01 | setup twice, same accelerator | second call: no additional list entries, status equal |
| ID-02 | setup, change accelerator, setup again | single entry, updated binding value, same path |
| ID-03 | setup → remove → setup | converges; allocator reuses lowest slot |
| ID-04 | remove twice | second call `False`, no writes |
| ID-05 | setup with pre-existing foreign custom entries | foreign entries byte-identical before/after |

**E. Escape / reset / hide & worker invalidation — `tests/test_command_view.py` extensions (existing style)**

| ID | Case | Assertion focus |
|---|---|---|
| ES-01 | Escape with prompt text | full reset incl. `_request_id` increment; window not hidden |
| ES-02 | Escape with empty prompt but non-empty output | reset, not hide |
| ES-03 | Escape with both empty after reset | `invalidate_request()` called; `hide()` on the root window recorded |
| ES-04 | reset_view() preserves v0.1.0 behavior | every assertion of existing `test_escape_resets_view` still passes unchanged |
| ES-05 | in-flight request + Escape | `_request_id` bumped; late `_finish_generation(old_id, …)` returns `GLib.SOURCE_REMOVE`; controls consistent |
| ES-06 | in-flight request + Escape-empty hide branch | late dispatch dropped; state clean on next `focus_prompt()` |
| ES-07 | `has_content()` truth table | whitespace-only prompt counts as empty; the in-flight placeholder `"..."` counts as content |
| ES-08 | copy timeout pending + reset | pending `timeout_add` cancelled |

**F. Activation, focus and close — `tests/test_window_activation.py` (display-required tier)**

| ID | Case | Assertion focus |
|---|---|---|
| AC-01 | first `do_activate()` | window created, is `active_window`, `present()` called |
| AC-02 | repeated `do_activate()` | same window object, `present()` called again, no second handler connection (signal connection count) |
| AC-03 | window already active at activation | `_focus_prompt` invoked directly; no reliance on signal |
| AC-04 | `notify::is-active` False→True after activation | `_focus_prompt` invoked exactly once |
| AC-05 | True→False transition (hide) | no focus action |
| AC-06 | `close-request` (handler invoked directly) | returns `True`; window hidden; application still holds it; no `destroy`; app does not quit |
| AC-07 | activation after hide | window re-presented, never destroyed/recreated |
| AC-08 | close with in-flight request | **no invalidation** (Section 9.6); late `_finish_generation` applies the result to the hidden view; state consistent on re-present |

**G. Regression — existing suite plus explicit checks**

| ID | Case |
|---|---|
| R-1 | full existing suite passes unmodified (`pytest -q`) |
| R-2 | `--bash-integration-path/--install-bashrc/--uninstall-bashrc` outputs and exit codes byte-identical (existing `test_cli.py` cases) |
| R-3 | `leanux.bash` `--` invocation contract unchanged (`test_bash_integration.py`) |
| R-4 | GUI missing-dependency SystemExit message unchanged (`test_audit_regressions.py`) |
| R-5 | `cli --help` epilog still lists all six documented exit codes |
| R-6 | pipeline tests (`test_pipeline.py`, `test_command.py`, `test_provider.py`, `test_generator.py`, `test_config.py`) untouched and green |
| R-7 | one-shot/interactive mode exit codes 0/1/2/3/4/130 (existing cases) |
| R-8 | `pytest test_command_view.py` legacy Escape test unchanged in its assertions (behavior preserved by `reset_view()`) |

---

## 11. Implementation Sequence

Each phase ends in a green, independently verifiable state. No phase changes public behavior of another module before its tests exist.

| Phase | Content | Files | Verification | Acceptance |
|---|---|---|---|---|
| **1** | Module skeleton: exceptions, constants, lazy `_gio()`/`_gtk()` accessors, `schema_available()`, `normalize_accelerator()`, `list_binding_paths()`, `find_leanux_binding()`, `next_free_binding_path()`, `get_status()` + fakes | `hotkey_gsettings.py`, `tests/test_hotkey_gsettings.py` | `pytest -q tests/test_hotkey_gsettings.py` | GS-01…05, GS-12, CF-02, CF-04 green; **module imports on a `gi`-less interpreter — no GI import at module load** (consistent with the lazy-accessor strategy, Sections 2.1/10.2) |
| **2** | Conflict scan: four-state `ConflictReport`, `scan_conflicts()`, aggregate verdict, `unknown` reports for missing schemas and observable uncertainty | same files | `pytest -q tests/test_hotkey_gsettings.py` | CF-01…09 green |
| **3** | Ordered writes, read-back, rollback, `resolve_binding_command()` (`shutil.which`), `setup_hotkey()`, `remove_hotkey()` | same files | `pytest -q tests/test_hotkey_gsettings.py` | GS-06…13, ID-01…05 green |
| **4** | CLI surface: flag group, `_validate_flag_groups()` **(runs before both handlers)**, `_handle_hotkey_flags()`, German outputs incl. status exit 0 and `ExecutableNotFoundError` → exit 2 | `cli.py`, `tests/test_cli_hotkey.py` | `pytest -q tests/test_cli_hotkey.py tests/test_cli.py` | CLI-01…15 green; R-2/R-5/R-7 stay green |
| **5** | GUI lifecycle: `MainWindow` (`close-request` handler, `present_for_activation`, one-time `notify::is-active` handler, window-level Escape controller), `CommandView` (`has_content`, `reset_view`, `invalidate_request`, `focus_prompt`), `app.py` delegation | `window.py`, `command_view.py`, `app.py`, `tests/test_window_activation.py`, `tests/test_command_view.py` | `pytest -q tests/test_command_view.py tests/test_window_activation.py` | ES-01…08, AC-01…08, R-8 green |
| **6** | Release hardening: full suite run, `pyproject.toml` version bump, README + `docs/TECHNICAL-SECURITY.md` sections (GSettings keys, version floor of Section 2.3, conflict limitations, Wayland focus note), manual QA matrix below | `pyproject.toml`, docs | `pytest -q` + manual matrix | R-1…R-8 green; docs merged |

**Manual QA matrix (Phase 6, GNOME 42 Wayland + X11 session):** setup with the default accelerator `<Super><Alt>space` on a stock, unmodified system (must register; then repeat on a system where any binding already uses Super+Alt+Space — must refuse, naming the source) → setup with a user-requested `<Super><Shift>space` on a stock system (must refuse, naming `…:switch-input-source-backward`) → setup with another free accelerator (absolute `leanux-gui` path stored; immediate trigger without re-login) → setup with `leanux-gui` removed from `PATH` (`Konfigurationsfehler`, no writes) → repeat press while focused → repeat press after hide → Escape reset → Escape hide → close button (content preserved) then hotkey → in-flight request during Escape (dropped) and during close (applied) → remove → `--hotkey-status` on a clean profile (`Keine Leanux-Tastenkombination registriert.`, exit 0) → GNOME Settings shows the entry and can be edited by hand without breaking recognition.

---

## 12. Technical Uncertainties and Decisions Requiring Clarification

| # | Issue | Status | Recommendation |
|---|---|---|---|
| O-1 | **Default accelerator.** Revision 1 proposed `<Super>space` (collides with `switch-input-source`); Revision 2 provisionally proposed `<Super><Shift>space` (collides with `switch-input-source-backward`, Section 5.4); the final approval set `<Super><Alt>space`, which no stock GNOME 42 default in the curated scan set carries. Conflict detection stays mandatory and availability is never assumed — user-modified bindings and `unknown` scans still refuse registration (Section 5.3). | **[CLOSED — approved final]** | Ship `<Super><Alt>space` as documented candidate; refuse on conflict with the remediation hint (Section 6.2). The `force` parameter is removed — no `--force` CLI option is designed in v0.2.0; a future override must first be introduced as an explicitly designed CLI option. Revisit the shipped default only after real-world usage data. |
| O-2 | **Wayland focus guarantee.** No public API delivers a timestamp through the D-Bus `activate` handover; the compositor may show "window is ready" instead of focusing (Section 8.3). | **[OPEN]** — accepted platform limit | Ship the event-driven design as specified; document the limitation in README. Do not implement timeout-based retry loops (explicitly forbidden by requirements). |
| O-3 | **Escape controller scope.** Moving Escape from the prompt controller to a window-level controller changes key-propagation behavior (Section 8.4). | **[OPEN]** — needs review of interaction with GTK shortcuts (e.g. future Adw.ShortcutController usage) | Proceed with the window-level controller; the prompt controller keeps Enter only. ES-01…03 and R-8 pin the behavior. |
| O-4 | **Existing Leanux binding with a different accelerator:** reconfigure in place (single entry, keeps user's slot) vs. create a second entry. | **[OPEN]** — needs confirmation | Reconfigure in place. Rationale: exactly one Leanux entry per session, removal stays trivial, no duplicate bindings. ID-02 pins it. |
| O-5 | **CI environment.** `MainWindow` tests require a GDK display; a real dconf write test requires a session bus. The repo has no CI configuration at all (verified). | **[OPEN]** — infrastructure decision | Unit tiers must stay display-free by design (10.1); the display tier skips gracefully without a display. Optional integration harness: `dbus-run-session` + `gsettings` binary, `skipif` when unavailable — add only if CI is introduced. |
| O-6 | **Naming and strings.** Module name (`hotkey_gsettings.py` vs alternatives), and whether new user-facing CLI strings stay German (repo convention) while the README documents them in English. | **[CLOSED — Phase 1 review]** | German user-facing CLI messages and diagnostics (consistency with cli.py/bashrc.py); **English for all source-code comments and docstrings** (Phase-1 review finding 5); module name as in Section 2.2. |
| O-7 | **`gsettings-desktop-schemas` availability check scope.** The list schema (`…media-keys`) and the relocatable binding schema ship together with gsd; on non-GNOME desktops both may be missing. `schema_available()` checks the binding schema; the list schema uses the same source and cannot exist without it (verified single file in gsd 42.1/44.1). | **[CLOSED as designed]** | A single availability check for `SCHEMA_ID` suffices; documented for reviewers. |

---

*Revision 2 (final, approved) — review corrections applied: explicit `close-request` hide-on-close handler (with a verified version-fact note, Section 2.3), default accelerator finalized to `<Super><Alt>space` by the approval with mandatory conflict detection (availability never assumed), cross-group validation before both handlers, `shutil.which()` executable resolution, fully lazy Gio/Gtk imports, `unknown` semantics for incomplete scans, inline Mermaid diagrams, `force` parameter removal, status-query exit code 0 for the not-configured answer, and the documented GTK 4.6 / GLib 2.72 / libadwaita 1.1 / PyGObject 3.42 floor. Approved for implementation; Section 11's phase order applies and each phase stops for independent review.*

*Phase 1 review (post-approval) corrections: Section 5.1 now documents GTK's verified canonical modifier order (Shift, Control, Alt, Meta, Super, Hyper) and the verified modifier-only parse semantics (`<Super>` parses successfully with keyval 0 and a nonzero mask → zero keyval rejected regardless of the mask); slot detection uses exact matching (bare canonical `customN` or the corresponding full binding path); the historical binding-path rule required the gsd prefix (superseded by Phase 2); current probing accepts all valid paths including `/`, with absolute/trailing slash and no `//` checks before any `Gio.Settings.new_with_path()` call; source comments/docstrings are English while user-facing CLI messages and diagnostics stay German (O-6).*

*Phase 2 review (post-approval) corrections: Sections 4.2/5.2 — gnome-settings-daemon does not enforce the canonical `custom-keybindings` prefix (verified: `init_kbd()` → `media_key_new_for_path()` → `g_settings_new_with_path()` with the supplied path), so conflict scanning and Leanux-binding recognition accept every syntactically valid listed path, including external prefixes; exact canonical `customN` matching remains exclusive to slot allocation (Sections 4.2/4.3), and syntax validation before `Gio.Settings.new_with_path()` is kept. Section 5.3 — the aggregate verdict validates all statuses before precedence. The historical claim of recoverable GSettings backend exceptions is superseded by the API-contract correction below.*

*Corrective review: `/` is valid and scanned/recognized; verdict validation rejects non-string and unhashable statuses with `ValueError`. The historical GLib.Error boundaries and injected backend-failure tests were removed following verification of the specific non-throwing GLib APIs.*

*API contract correction: the seven reviewed GLib 2.72.0 operations have no `GError **` output or throwing annotation. See [gsettings.c](https://github.com/GNOME/glib/blob/2.72.0/gio/gsettings.c#L1213), [gsettingsschema.c](https://github.com/GNOME/glib/blob/2.72.0/gio/gsettingsschema.c#L375), and [gsettingsbackend.c](https://github.com/GNOME/glib/blob/2.72.0/gio/gsettingsbackend.c#L686). Invalid paths cause a critical diagnostic and NULL return under normal GLib logging; missing schemas use fatal `g_error()` during construction. Fatal-critical logging configurations may also terminate on invalid paths. Path validation and schema prechecks remain required. Phase 3 remains unauthorized.*
