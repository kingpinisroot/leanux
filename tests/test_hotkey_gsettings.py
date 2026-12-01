"""Phase 1/2 scanner tests using Gio/Gtk fakes.

Unknown covers observable uncertainty only. GSettings getters have no
recoverable GError channel and can return defaults without identifying a
backend failure. Optional real-GI tests verify the non-throwing metadata and
default fallback with an isolated memory backend; they never write dconf.
Root/external paths, verdict validation and programming-error propagation
remain covered. Setup/removal belong to Phase 3.
"""

import importlib
import os
import subprocess
import sys
from pathlib import Path

import pytest

import leanux.hotkey_gsettings as hk

REPO_ROOT = Path(__file__).resolve().parent.parent
BASE = hk.BINDING_BASE_PATH


class FakeVariant:
    """Recreation of the used GVariant surface: type string + unpack()."""

    def __init__(self, type_string, value):
        self._type_string = type_string
        self._value = value

    def get_type_string(self):
        return self._type_string

    def unpack(self):
        return self._value


class FakeSettings:
    """Dict-backed fake for the used Gio.Settings surface (10.2)."""

    def __init__(self, values=None, fail_writes=()):
        self.values = dict(values or {})
        self.writes = []  # (method, key, value) in call order (GS-06, Phase 3)
        self.resets = []
        self.synced = 0
        self._fail_writes = set(fail_writes)

    def list_keys(self):
        return sorted(self.values)

    def get_value(self, key):
        value = self.values[key]
        if isinstance(value, str):
            return FakeVariant("s", value)
        if isinstance(value, list):
            return FakeVariant("as", list(value))
        return FakeVariant("i", value)

    def get_string(self, key):
        value = self.values.get(key, "")
        return value if isinstance(value, str) else ""

    def get_strv(self, key):
        value = self.values.get(key, [])
        return list(value) if isinstance(value, list) else []

    def set_string(self, key, value):
        self.writes.append(("set_string", key, value))
        self.values[key] = value
        return ("set_string", key) not in self._fail_writes

    def set_strv(self, key, value):
        self.writes.append(("set_strv", key, list(value)))
        self.values[key] = list(value)
        return ("set_strv", key) not in self._fail_writes

    def reset(self, key):
        self.resets.append(key)
        self.values.pop(key, None)

    def sync(self):
        self.synced += 1


class FakeSchema:
    """Truthiness placeholder for a found Gio.SettingsSchema."""


class FakeSchemaSource:
    """Fake for Gio.SettingsSchemaSource.get_default().lookup()."""

    def __init__(self, known_ids):
        self.known_ids = set(known_ids)

    def lookup(self, schema_id, recursive):
        if schema_id in self.known_ids:
            return FakeSchema()
        return None


class _SchemaSourceNamespace:
    """Provides the access _gio().SettingsSchemaSource.get_default()."""

    def __init__(self, source):
        self._source = source

    def get_default(self):
        return self._source


class _SettingsNamespace:
    """Provides Gio.Settings.new()/new_with_path()."""

    def __init__(self, gio):
        self._gio = gio

    def new(self, schema_id):
        return self._gio.settings_for(schema_id, None)

    def new_with_path(self, schema_id, path):
        return self._gio.settings_for(schema_id, path)


class FakeGio:
    """Fake for the used Gio surface (Settings + schema source)."""

    def __init__(self, known_ids=None, settings=None):
        if known_ids is None:
            known_ids = (hk.SCHEMA_ID, hk.LIST_SCHEMA_ID, *hk.CANDIDATE_SCHEMAS)
        self.settings = dict(settings or {})  # (schema_id, path) -> FakeSettings
        self.requested_paths = []  # new_with_path calls (GS-04)
        self.SettingsSchemaSource = _SchemaSourceNamespace(FakeSchemaSource(known_ids))
        self.Settings = _SettingsNamespace(self)

    def settings_for(self, schema_id, path):
        if path is not None:
            self.requested_paths.append((schema_id, path))
        key = (schema_id, path)
        if key not in self.settings:
            # Real Gio returns an object with schema defaults for valid
            # schemas/paths; the empty fake is sufficient here.
            self.settings[key] = FakeSettings()
        return self.settings[key]


class FakeGtk:
    """Recreation of the used Gtk.accelerator_parse/accelerator_name surface.

    Semantics mirror gtkaccelgroup.c (GTK 4, gtk-4-6 branch):

    * accelerator_parse() returns (ok, keyval, mods); on failure keyval and
      mods are zeroed. Known modifier tags are consumed even when no key
      follows, so a modifier-only string like "<Super>" parses
      "successfully" as (True, 0, SUPER_MASK) — Phase-1 review finding 1.
      The empty string parses as (True, 0, 0), an unterminated "<..." tag
      runs to the end of the string and yields (True, 0, 0), an unknown
      "<...>" tag is skipped and the remainder (starting with ">") then
      fails as a key name, and a keycode form ("0x2f") always fails in
      accelerator_parse() because no keycode storage is requested.
    * accelerator_name() renders modifiers in the canonical GTK order
      Shift, Control, Alt, Meta, Super, Hyper (mask_text[], Phase-1 review
      finding 4); an unresolvable keyval contributes the empty string, so
      (0, SUPER_MASK) renders as "<Super>".

    Keyval numbers are the real GDK values for the covered names
    (GDK_KEY_space = 0x20, GDK_KEY_a/A, GDK_KEY_F3/F4, XF86XK_Keyboard =
    0x1008FFB3); tests rely on parse/name round-trip identity, never on
    other numeric values.
    """

    SHIFT_MASK = 1 << 0
    CONTROL_MASK = 1 << 2
    MOD1_MASK = 1 << 3  # GDK_ALT_MASK
    SUPER_MASK = 1 << 26
    HYPER_MASK = 1 << 27
    META_MASK = 1 << 28

    # Modifier tags in the exact order and set of gtkaccelgroup.c's parser
    # (case-insensitive); <Primary> maps to Control.
    _MODIFIER_TAGS = (
        ("<primary>", CONTROL_MASK),
        ("<control>", CONTROL_MASK),
        ("<shift>", SHIFT_MASK),
        ("<shft>", SHIFT_MASK),
        ("<ctrl>", CONTROL_MASK),
        ("<ctl>", CONTROL_MASK),
        ("<alt>", MOD1_MASK),
        ("<meta>", META_MASK),
        ("<hyper>", HYPER_MASK),
        ("<super>", SUPER_MASK),
    )

    _KEYVALS = {
        "space": 32,
        "a": 97,
        "A": 65,
        "k": 107,
        "s": 115,
        "F3": 65469,
        "F4": 65470,
        "XF86Keyboard": 0x1008FFB3,
    }

    _KEY_NAMES = {value: name for name, value in _KEYVALS.items()}

    _NAME_ORDER = (
        ("<Shift>", SHIFT_MASK),
        ("<Control>", CONTROL_MASK),
        ("<Alt>", MOD1_MASK),
        ("<Meta>", META_MASK),
        ("<Super>", SUPER_MASK),
        ("<Hyper>", HYPER_MASK),
    )

    @staticmethod
    def _to_lower_keyval(keyval):
        # gdk_keyval_to_lower() for the ASCII range covered by the double.
        if 65 <= keyval <= 90:
            return keyval + 32
        return keyval

    def accelerator_parse(self, value):
        if not isinstance(value, str):
            return False, 0, 0
        keyval = 0
        mods = 0
        error = False
        i = 0
        n = len(value)
        lowered = value.lower()
        while i < n:
            if value[i] == "<":
                for tag, mask in self._MODIFIER_TAGS:
                    if lowered.startswith(tag, i):
                        i += len(tag)
                        mods |= mask
                        break
                else:
                    # Unknown tag: gtkaccelgroup.c skips to ">" and the next
                    # loop pass re-parses from there (which then fails as a
                    # key name); without ">" it runs to the end of the
                    # string.
                    j = i
                    while j < n and value[j] != ">":
                        j += 1
                    i = j
                    continue
                continue
            # Key part: gtkaccelgroup.c parses the whole remaining string.
            tail = value[i:]
            if (
                len(tail) >= 4
                and tail[0] == "0"
                and tail[1] == "x"
                and all(c in "0123456789abcdefABCDEF" for c in tail[2:4])
            ):
                # Keycode present without requested keycode storage: parse
                # error (accelerator_parse always passes codes == NULL).
                error = True
                break
            keyval = self._KEYVALS.get(tail)
            if keyval is None:
                # gdk_keyval_from_name() → GDK_KEY_VoidSymbol.
                error = True
                break
            break
        if error:
            keyval = 0
            mods = 0
        return not error, self._to_lower_keyval(keyval), mods

    def accelerator_name(self, keyval, mods):
        keyval = self._to_lower_keyval(keyval)
        # gdk_keyval_name() returns NULL for unresolvable keyvals; GTK then
        # appends the empty string.
        name = self._KEY_NAMES.get(keyval, "")
        prefix = "".join(text for text, mask in self._NAME_ORDER if mods & mask)
        return prefix + name


class _ZeroKeyvalGtk:
    """Adversarial double: GTK parse result configurable, zero keyval kept.

    Used to pin the normalize_accelerator() guard contract — a zero keyval
    must be rejected regardless of the success flag and the modifier mask
    (Phase-1 review finding 1).
    """

    def __init__(self, parse_result):
        self._parse_result = parse_result

    def accelerator_parse(self, value):
        return self._parse_result

    def accelerator_name(self, keyval, mods):
        return f"<stub>{keyval:x}/{mods:x}"


def _patch_gio(monkeypatch, gio):
    monkeypatch.setattr(hk, "_gio", lambda: gio)


def _patch_gtk(monkeypatch, gtk):
    monkeypatch.setattr(hk, "_gtk", lambda: gtk)


def _populated_gio(paths_with_values):
    """FakeGio with list schema and one FakeSettings per binding path."""
    list_settings = FakeSettings(
        {hk.LIST_KEY: [path for path, _ in paths_with_values]}
    )
    binding_settings = {
        (hk.SCHEMA_ID, path): FakeSettings(values)
        for path, values in paths_with_values
    }
    return FakeGio(
        settings={(hk.LIST_SCHEMA_ID, None): list_settings, **binding_settings}
    )


def _leanux_entry(path, binding="<Super>k", command="/usr/bin/leanux-gui"):
    return (path, {"name": "Leanux", "binding": binding, "command": command})


# --- GS-01: schema_available() and the gi-free module import ------------------


class TestGs01SchemaAvailability:
    def test_true_when_schema_known(self, monkeypatch):
        _patch_gio(monkeypatch, FakeGio(known_ids=(hk.SCHEMA_ID,)))
        assert hk.schema_available() is True

    def test_false_when_schema_missing(self, monkeypatch):
        _patch_gio(monkeypatch, FakeGio(known_ids=(hk.LIST_SCHEMA_ID,)))
        assert hk.schema_available() is False

    def test_false_when_gi_unimportable(self, monkeypatch):
        def _raise():
            raise hk.SchemaUnavailableError("GI nicht verfügbar: kein PyGObject")

        monkeypatch.setattr(hk, "_gio", _raise)
        assert hk.schema_available() is False

    def test_module_imports_without_gi_in_process(self, monkeypatch):
        """gi=None in sys.modules makes import gi fail (10.2)."""
        monkeypatch.setattr(sys, "modules", {**sys.modules, "gi": None})
        saved = sys.modules.pop("leanux.hotkey_gsettings", None)
        try:
            module = importlib.import_module("leanux.hotkey_gsettings")
        finally:
            if saved is not None:
                sys.modules["leanux.hotkey_gsettings"] = saved
        assert module.DEFAULT_ACCELERATOR == "<Super><Alt>space"

    def test_module_imports_on_gi_less_interpreter(self):
        """Subprocess: gi blocked, module loads, accessors remain untouched."""
        code = (
            "import sys; sys.modules['gi'] = None; "
            "import leanux.hotkey_gsettings as m; "
            "assert m._GIO_MODULE is None and m._GTK_MODULE is None; "
            "print('ok')"
        )
        env = dict(os.environ)
        env["PYTHONPATH"] = (
            str(REPO_ROOT / "src") + os.pathsep + env.get("PYTHONPATH", "")
        )
        result = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            env=env,
            cwd=REPO_ROOT,
            timeout=60,
        )
        assert result.returncode == 0, result.stderr
        assert "ok" in result.stdout


# --- GS-02/GS-03: normalize_accelerator() ------------------------------------


class TestGs02NormalizeAccelerator:
    def test_canonical_form_and_order_insensitivity(self, monkeypatch):
        _patch_gtk(monkeypatch, FakeGtk())
        canonical = hk.normalize_accelerator("<Super><Alt>space")
        # Canonical spelling follows accelerator_name(): Alt before Super.
        assert canonical == "<Alt><Super>space"
        # Order in the input string is irrelevant — (keyval, mods) compare.
        assert hk.normalize_accelerator("<Alt><Super>space") == canonical
        # Idempotence: normalizing again changes nothing.
        assert hk.normalize_accelerator(canonical) == canonical

    def test_spelling_variants_are_equal(self, monkeypatch):
        _patch_gtk(monkeypatch, FakeGtk())
        assert hk.normalize_accelerator("<Ctrl>a") == hk.normalize_accelerator(
            "<Control>a"
        )

    def test_canonical_modifier_order_is_shift_control_alt_meta_super_hyper(
        self, monkeypatch
    ):
        """Phase-1 review finding 4: GTK's verified canonical order."""
        _patch_gtk(monkeypatch, FakeGtk())
        # Any input order normalizes to the fixed accelerator_name() order.
        assert hk.normalize_accelerator("<Hyper><Meta><Super><Alt><Ctrl><Shift>a") == (
            "<Shift><Control><Alt><Meta><Super><Hyper>a"
        )
        # Shift renders before Super for the stock conflict vector.
        assert hk.normalize_accelerator("<Super><Shift>space") == (
            "<Shift><Super>space"
        )

    def test_matches_real_gtk_vectors(self, monkeypatch):
        """Vectors verified against gtkaccelgroup.c (GTK 4, gtk-4-6)."""
        gtk = FakeGtk()
        # Known modifier tags are case-insensitive and include <Shft>.
        assert gtk.accelerator_parse("<SUPER>a") == (True, 97, gtk.SUPER_MASK)
        assert gtk.accelerator_parse("<Shft>k") == (True, 107, gtk.SHIFT_MASK)
        assert gtk.accelerator_parse("<Primary>a") == (True, 97, gtk.CONTROL_MASK)
        # An unknown <...> tag is skipped; the remainder then fails as a key.
        assert gtk.accelerator_parse("<Unbekannt>a") == (False, 0, 0)
        # A keycode form always fails accelerator_parse (no storage passed).
        assert gtk.accelerator_parse("0x2f") == (False, 0, 0)
        # accelerator_name renders an unresolvable keyval as empty string.
        assert gtk.accelerator_name(0, gtk.SUPER_MASK) == "<Super>"


class TestGs03NormalizeRejectsUnparseable:
    def test_vectors(self, monkeypatch):
        _patch_gtk(monkeypatch, FakeGtk())
        assert hk.normalize_accelerator("<Super>notakey") is None
        assert hk.normalize_accelerator("") is None
        assert hk.normalize_accelerator("<Unbekannt>a") is None

    def test_modifier_only_accelerators_are_rejected(self, monkeypatch):
        """Phase-1 review finding 1: GTK parses '<Super>' as
        (True, 0, SUPER_MASK) — a zero keyval must be rejected regardless
        of the modifier mask."""
        _patch_gtk(monkeypatch, FakeGtk())
        # Real-GTK-representing vectors: successful parse, keyval 0.
        assert hk.normalize_accelerator("<Super>") is None
        assert hk.normalize_accelerator("<Control>") is None
        assert hk.normalize_accelerator("<Super><Alt>") is None
        # Unterminated tag: GTK yields (True, 0, 0) — also rejected.
        assert hk.normalize_accelerator("<Super") is None

    def test_zero_keyval_rejected_regardless_of_mask_and_success(self, monkeypatch):
        """The guard contract, pinned with adversarial parse results."""
        vectors = [
            (True, 0, FakeGtk.SUPER_MASK),
            (True, 0, 0),
            (False, 0, FakeGtk.SHIFT_MASK),
            (False, 0, FakeGtk.SUPER_MASK | FakeGtk.HYPER_MASK),
        ]
        for parse_result in vectors:
            _patch_gtk(monkeypatch, _ZeroKeyvalGtk(parse_result))
            assert hk.normalize_accelerator("<anything>") is None, vectors


# --- GS-04/GS-05: path format and slot allocation -----------------------------


class TestGs04PathFormat:
    def test_allocator_emits_absolute_path_with_trailing_slash(self):
        path = hk.next_free_binding_path(["custom0", "custom2"])
        assert path == BASE + "custom1/"
        assert path.startswith("/") and path.endswith("/")

    def test_new_with_path_receives_full_listed_path(self, monkeypatch):
        gio = _populated_gio(
            [
                (
                    BASE + "custom3/",
                    {"name": "Leanux", "binding": "<Super>k", "command": "leanux-gui"},
                )
            ]
        )
        _patch_gio(monkeypatch, gio)
        assert hk.find_leanux_binding() == (BASE + "custom3/", "<Super>k")
        assert gio.requested_paths == [(hk.SCHEMA_ID, BASE + "custom3/")]


class TestGs05LowestFreeSlot:
    def test_vectors(self):
        assert hk.next_free_binding_path(["custom0", "custom2"]) == BASE + "custom1/"
        assert hk.next_free_binding_path([]) == BASE + "custom0/"
        # Foreign, empty and None entries are ignored (Section 4.3).
        assert hk.next_free_binding_path(["custom0", "nonsense", "", None]) == (
            BASE + "custom1/"
        )
        # Full paths count as slots.
        assert hk.next_free_binding_path([BASE + "custom0/"]) == BASE + "custom1/"

    def test_exact_matching_only(self):
        """Phase-1 review finding 3: exact match, no permissive substrings."""
        # Bare identifiers occupy slots …
        assert hk.next_free_binding_path(["custom3"]) == BASE + "custom0/"
        # … but substrings and non-canonical spellings do not.
        assert hk.next_free_binding_path(["mycustom3"]) == BASE + "custom0/"
        assert hk.next_free_binding_path(["custom03"]) == BASE + "custom0/"
        assert hk.next_free_binding_path(["custom-3"]) == BASE + "custom0/"
        assert hk.next_free_binding_path(["custom3/"]) == BASE + "custom0/"

    def test_unrelated_paths_ending_in_customN_do_not_occupy_slots(self):
        """Phase-1 review finding 3: only the corresponding full GNOME
        binding path counts — a foreign path that merely ends in customN
        must not influence the allocation."""
        unrelated = [
            "/foo/bar/custom3/",
            "/org/gnome/other/tool/custom5/",
            "/org/gnome/settings-daemon/plugins/media-keys/other/custom7/",
        ]
        assert hk.next_free_binding_path(unrelated) == BASE + "custom0/"
        # The corresponding full path does occupy its slot (lowest free is
        # custom0; with custom0 also taken the allocator must move past 3).
        assert hk.next_free_binding_path([BASE + "custom3/"]) == BASE + "custom0/"
        assert hk.next_free_binding_path(["custom0", BASE + "custom3/"]) == (
            BASE + "custom1/"
        )
        assert hk.next_free_binding_path(
            ["custom0", "custom1", "custom2", BASE + "custom3/"]
        ) == BASE + "custom4/"
        # Mixed forms: bare identifier and full path both count.
        assert hk.next_free_binding_path(["custom0", BASE + "custom2/"]) == (
            BASE + "custom1/"
        )

    def test_full_path_without_trailing_slash_is_not_a_slot(self):
        assert hk.next_free_binding_path([BASE + "custom3"]) == BASE + "custom0/"

    def test_leading_zero_slot_is_ignored(self):
        assert hk.next_free_binding_path([BASE + "custom03/"]) == BASE + "custom0/"


# --- Path validation before Gio.Settings.new_with_path() (Phase-1 review
# --- finding 2, probe rule corrected by Phase-2 review finding 2) -----------


class TestBindingPathValidation:
    def test_dconf_validity_rules(self):
        assert hk._is_valid_dconf_path(BASE + "custom0/") is True
        assert hk._is_valid_dconf_path("custom0") is False  # not absolute
        assert hk._is_valid_dconf_path("/org/foo") is False  # no trailing slash
        assert hk._is_valid_dconf_path(BASE + "custom0//") is False  # "//"
        assert hk._is_valid_dconf_path(BASE + "//x/") is False  # "//"
        # Corrective review finding 2: GLib's path_is_valid() (glib
        # 2.72.0, gio/gsettings.c) imposes no minimum length — "/" starts
        # with "/", ends with "/" and contains no "//", so it is VALID
        # (the former len(path) >= 2 assertion wrongly rejected it):
        assert hk._is_valid_dconf_path("/") is True
        assert hk._is_valid_dconf_path("") is False
        assert hk._is_valid_dconf_path(None) is False  # type: ignore[arg-type]

    def test_plausibility_is_dconf_validity_external_paths_included(self):
        """Phase-2 review finding 2: gsd does not enforce the canonical
        prefix — init_kbd() passes every listed entry directly to
        media_key_new_for_path(), which calls g_settings_new_with_path()
        with the supplied path. Probing therefore accepts every
        syntactically valid GSettings path, including external prefixes;
        syntactically invalid paths stay rejected before Gio."""
        assert hk._is_plausible_binding_path(BASE + "custom0/") is True
        assert hk._is_plausible_binding_path(BASE) is True  # prefix itself
        assert hk._is_plausible_binding_path("/") is True  # GLib-valid root
        # External but valid paths are plausible (superseded finding):
        assert hk._is_plausible_binding_path("/org/gnome/other/custom0/") is True
        assert hk._is_plausible_binding_path("/org/foo/leanux/") is True
        assert hk._is_plausible_binding_path(BASE + "customX/") is True
        # Invalid paths stay invalid regardless of prefix:
        assert hk._is_plausible_binding_path("/org/foo") is False  # no trailing /
        assert hk._is_plausible_binding_path("/org/foo//leanux/") is False  # "//"
        assert hk._is_plausible_binding_path("custom0") is False  # not absolute
        assert hk._is_plausible_binding_path("") is False
        assert hk._is_plausible_binding_path(None) is False  # type: ignore[arg-type]

    def test_find_leanux_binding_skips_malformed_entries_before_gio(
        self, monkeypatch
    ):
        """Syntactically invalid entries are skipped BEFORE
        Gio.Settings.new_with_path(); valid external paths are probed
        (Phase-2 review finding 2)."""
        gio = _populated_gio(
            [
                (BASE + "custom1//", {"command": "leanux-gui"}),  # consecutive slash
                ("/org/gnome/other/custom2/", {"command": "/usr/bin/other-tool"}),  # valid external, foreign
                (BASE + "custom4", {"command": "leanux-gui"}),  # no trailing slash
                ("custom5", {"command": "leanux-gui"}),  # not a path
                ("", {"command": "leanux-gui"}),  # empty entry
                _leanux_entry(BASE + "custom3/", binding="<Alt>k"),
            ]
        )
        _patch_gio(monkeypatch, gio)
        assert hk.find_leanux_binding() == (BASE + "custom3/", "<Alt>k")
        # Only syntactically valid paths were ever requested from Gio —
        # including the external one, in list order:
        assert gio.requested_paths == [
            (hk.SCHEMA_ID, "/org/gnome/other/custom2/"),
            (hk.SCHEMA_ID, BASE + "custom3/"),
        ]

    def test_get_status_skips_malformed_entries_and_finds_the_binding(
        self, monkeypatch
    ):
        gio = _populated_gio(
            [
                (BASE + "custom0//", {"command": "leanux-gui"}),
                _leanux_entry(BASE + "custom1/", binding="<Super>k"),
            ]
        )
        _patch_gio(monkeypatch, gio)
        _patch_gtk(monkeypatch, FakeGtk())
        status = hk.get_status()
        assert status.configured is True
        assert status.path == BASE + "custom1/"
        # Only the valid path was ever requested from Gio (find probe, status
        # re-read and the Phase-2 scan each legitimately re-read it):
        assert set(gio.requested_paths) == {(hk.SCHEMA_ID, BASE + "custom1/")}


def test_list_binding_paths_filters_empty_entries(monkeypatch):
    list_settings = FakeSettings(
        {hk.LIST_KEY: [BASE + "custom0/", "", BASE + "custom1/"]}
    )
    gio = FakeGio(settings={(hk.LIST_SCHEMA_ID, None): list_settings})
    _patch_gio(monkeypatch, gio)
    assert hk.list_binding_paths() == [BASE + "custom0/", BASE + "custom1/"]


def test_access_paths_raise_when_binding_schema_missing(monkeypatch):
    gio = FakeGio(known_ids=(hk.LIST_SCHEMA_ID,))
    _patch_gio(monkeypatch, gio)
    with pytest.raises(hk.SchemaUnavailableError):
        hk.list_binding_paths()
    with pytest.raises(hk.SchemaUnavailableError):
        hk.get_status()


def test_access_paths_raise_when_gi_unavailable(monkeypatch):
    def _raise():
        raise hk.SchemaUnavailableError("GI nicht verfügbar")

    monkeypatch.setattr(hk, "_gio", _raise)
    with pytest.raises(hk.SchemaUnavailableError):
        hk.list_binding_paths()


# --- GS-12: find_leanux_binding() recognizes via command basename -------------


class TestGs12FindLeanuxBinding:
    def test_recognizes_absolute_command_path(self, monkeypatch):
        gio = _populated_gio(
            [
                (
                    BASE + "custom1/",
                    {
                        "name": "Screenshot",
                        "binding": "<Alt>p",
                        "command": "/usr/bin/gnome-screenshot",
                    },
                ),
                _leanux_entry(BASE + "custom3/", binding="<Super>k"),
            ]
        )
        _patch_gio(monkeypatch, gio)
        # First matching list entry wins.
        assert hk.find_leanux_binding() == (BASE + "custom3/", "<Super>k")

    def test_recognizes_bare_command_name_and_renamed_entry(self, monkeypatch):
        gio = _populated_gio(
            [
                (
                    BASE + "custom0/",
                    {"name": "Renamed", "binding": "<Alt>g", "command": "leanux-gui"},
                )
            ]
        )
        _patch_gio(monkeypatch, gio)
        assert hk.find_leanux_binding() == (BASE + "custom0/", "<Alt>g")

    def test_skips_malformed_entries(self, monkeypatch):
        gio = _populated_gio(
            [
                (BASE + "custom0/", {}),  # empty command → skipped
                (BASE + "custom1/", {"command": '"open quote'}),  # shlex error
                (BASE + "custom2/", {"command": "/usr/bin/other-tool"}),  # foreign
                _leanux_entry(BASE + "custom4/", binding="<Alt>k"),
            ]
        )
        # Malformed list entry (not a dconf path):
        gio.settings[(hk.LIST_SCHEMA_ID, None)].values[hk.LIST_KEY].append("no-path")
        _patch_gio(monkeypatch, gio)
        assert hk.find_leanux_binding() == (BASE + "custom4/", "<Alt>k")
        # The malformed entry was never requested as a Settings object; every
        # requested path is syntactically valid (Phase-2 review finding 2):
        assert "no-path" not in [path for _, path in gio.requested_paths]
        assert all(
            hk._is_valid_dconf_path(path) for _, path in gio.requested_paths
        )

    def test_none_when_only_foreign_entries(self, monkeypatch):
        gio = _populated_gio(
            [
                (
                    BASE + "custom0/",
                    {"command": "/usr/bin/other-tool", "binding": "<Alt>k"},
                )
            ]
        )
        _patch_gio(monkeypatch, gio)
        assert hk.find_leanux_binding() is None

    def test_none_on_empty_list(self, monkeypatch):
        gio = _populated_gio([])
        _patch_gio(monkeypatch, gio)
        assert hk.find_leanux_binding() is None


# --- CF-02: the read helper over 'as' and 's' values --------------------------


class TestCf02ReaderValueShapes:
    """CF-02 at the helper level: _candidates_from_value() reshapes one
    already fetched GVariant. (Corrective review findings 1/3 split the
    former _iter_binding_candidates(): the external list_keys()/get_value()
    reads now live in the scan, performed per key; the shaping
    logic itself is pure Python and stays unguarded.)"""

    @staticmethod
    def _candidates(settings):
        """All candidates of a fake settings object, per enumerated key."""
        out = []
        for key in settings.list_keys():
            out.extend(hk._candidates_from_value(settings.get_value(key)))
        return out

    def test_as_elements_are_yielded_individually(self):
        settings = FakeSettings(
            {
                "switch-input-source": ["<Super>space", "XF86Keyboard"],
                "close": ["<Alt>F4", "<Super>w"],
            }
        )
        assert set(self._candidates(settings)) == {
            "<Super>space",
            "XF86Keyboard",
            "<Alt>F4",
            "<Super>w",
        }

    def test_s_values_are_yielded(self):
        settings = FakeSettings({"overlay-key": "<Super>s"})
        assert self._candidates(settings) == ["<Super>s"]

    def test_non_string_shapes_are_skipped(self):
        settings = FakeSettings({"num-workspaces": 4, "dynamic-workspaces": True})
        assert self._candidates(settings) == []

    def test_as_elements_yield_one_candidate_per_element(self):
        """Array shape → exactly len(array) candidates (per-element decisions
        by the scan, CF-04); a 1-element 's' key yields exactly one."""
        settings = FakeSettings({"many": ["", "@@@", "<Alt>F4"], "one": "<Super>k"})
        assert self._candidates(settings) == ["", "@@@", "<Alt>F4", "<Super>k"]


# --- CF-04: unparseable stored values do not end the scan ---------------------


class TestCf04UnparseableStoredValues:
    def test_reader_surfaces_unparseable_candidates_and_continues(self):
        settings = FakeSettings(
            {
                "broken": ["", "<Super>notakey"],
                "empty": "",
                "good": ["<Super>k"],
            }
        )
        candidates = {
            key: list(hk._candidates_from_value(settings.get_value(key)))
            for key in settings.list_keys()
        }
        # Nothing raises, nothing is silently swallowed — the Phase-2 scan
        # decides per candidate (unknown for parse failures, skip for GTK's
        # parseable-but-empty zero-keyval values).
        assert candidates["good"] == ["<Super>k"]
        assert candidates["broken"] == ["", "<Super>notakey"]
        assert candidates["empty"] == [""]

    def test_scan_over_curated_schemas_continues_despite_garbage(self, monkeypatch):
        """Garbage in one curated schema does not end the scan: the
        unparseable value yields a per-key unknown (source names
        schema:key), while the healthy mutter overlay-key still yields its
        conflict."""
        wm = FakeSettings({"switch-input-source": ["<Super>space"], "broken": ["@@@"]})
        mutter = FakeSettings({"overlay-key": "<Super>s"})
        gio = FakeGio(
            settings={
                (_WM, None): wm,
                ("org.gnome.mutter", None): mutter,
            }
        )
        _patch_scan(monkeypatch, gio)
        reports = hk.scan_conflicts("<Super>s")
        conflicts = [r for r in reports if r.status == hk.STATUS_CONFLICT]
        assert [c.source for c in conflicts] == ["org.gnome.mutter:overlay-key"]
        unknowns = [r for r in reports if r.status == hk.STATUS_UNKNOWN]
        assert [u.source for u in unknowns] == [
            f"{_WM}:broken"
        ]
        assert "@@@" in unknowns[0].detail


# --- get_status() (Phase-1 scope) ---------------------------------------------


class TestGetStatusPhase1:
    def test_not_configured(self, monkeypatch):
        _patch_gio(monkeypatch, _populated_gio([]))
        status = hk.get_status()
        assert status.configured is False
        assert status.accelerator is None
        assert status.path is None
        assert status.conflicts == ()  # nothing configured → nothing scanned

    def test_configured_fields(self, monkeypatch):
        _patch_gio(
            monkeypatch,
            _populated_gio([_leanux_entry(BASE + "custom2/")]),
        )
        _patch_gtk(monkeypatch, FakeGtk())
        status = hk.get_status()
        assert status.configured is True
        assert status.path == BASE + "custom2/"
        assert status.accelerator == "<Super>k"
        assert status.normalized_accelerator == "<Super>k"
        assert status.command == "/usr/bin/leanux-gui"
        assert status.name == "Leanux"
        # Phase 2: the conflicts field is wired to scan_conflicts(); the
        # configured binding matches its own accelerator → one leanux report.
        assert len(status.conflicts) == 1
        assert status.conflicts[0].status == hk.STATUS_LEANUX
        assert status.conflicts[0].source == (
            "custom-keybindings/custom2 (command: /usr/bin/leanux-gui)"
        )


# --- Phase 2: scan_conflicts(), aggregate verdict, unknown semantics ----------
# CF-01…CF-09 per Specification 10.3 C. The setup_hotkey()-side halves of
# CF-03/CF-05/CF-08 ("setup proceeds/refuses with zero writes") belong to the
# Phase 3 suite (phase boundary, Section 11); everything observable at the
# scan level is pinned here.

_WM = "org.gnome.desktop.wm.keybindings"


def _stock_42_gio():
    """FakeGio carrying the verified stock GNOME 42 default subset (5.4):
    wm.keybindings switch-input-source(-backward) and activate-window-menu,
    mutter overlay-key. Every value parses with the FakeGtk registry."""
    wm = FakeSettings(
        {
            "activate-window-menu": ["<Alt>space"],
            "switch-input-source": ["<Super>space", "XF86Keyboard"],
            "switch-input-source-backward": [
                "<Shift><Super>space",
                "<Shift>XF86Keyboard",
            ],
        }
    )
    mutter = FakeSettings({"overlay-key": "<Super>s"})
    return FakeGio(
        settings={
            (_WM, None): wm,
            ("org.gnome.mutter", None): mutter,
        }
    )


def _patch_scan(monkeypatch, gio):
    _patch_gio(monkeypatch, gio)
    _patch_gtk(monkeypatch, FakeGtk())


class TestCf01ConflictAgainstStockDefault:
    def test_conflict_source_names_schema_and_key(self, monkeypatch):
        _patch_scan(monkeypatch, _stock_42_gio())
        reports = hk.scan_conflicts("<Super>space")
        assert hk.aggregate_verdict(reports) == hk.STATUS_CONFLICT
        conflicts = [r for r in reports if r.status == hk.STATUS_CONFLICT]
        assert [c.source for c in conflicts] == [
            f"{_WM}:switch-input-source"
        ]
        assert conflicts[0].accelerator == "<Super>space"
        assert conflicts[0].detail is None

    def test_scan_is_complete_for_stock_defaults(self, monkeypatch):
        """XF86Keyboard is a real keysym (XF86XK_Keyboard), so the stock
        defaults contain no parse failures — the scan reports the conflict
        and nothing else."""
        _patch_scan(monkeypatch, _stock_42_gio())
        reports = hk.scan_conflicts("<Super>space")
        assert [r.status for r in reports] == [hk.STATUS_CONFLICT]


class TestCf02ValueShapes:
    def test_as_and_s_shapes_both_match(self, monkeypatch):
        target = "<Control>a"
        wm = FakeSettings({"close": [target]})  # 'as'-typed key
        media = FakeSettings({"fake-media-key": "<Primary>a"})  # 's'-typed key
        gio = FakeGio(
            settings={
                (_WM, None): wm,
                (hk.LIST_SCHEMA_ID, None): media,
            }
        )
        _patch_scan(monkeypatch, gio)
        reports = hk.scan_conflicts(target)  # <Primary> absorbs to Control
        conflicts = [r for r in reports if r.status == hk.STATUS_CONFLICT]
        assert {c.source for c in conflicts} == {
            f"{_WM}:close",
            f"{hk.LIST_SCHEMA_ID}:fake-media-key",
        }
        assert hk.aggregate_verdict(reports) == hk.STATUS_CONFLICT

    def test_media_keys_list_key_is_never_scanned_as_a_binding(self, monkeypatch):
        media = FakeSettings(
            {hk.LIST_KEY: [BASE + "custom0/"], "good": "<Alt>F4"}
        )
        gio = FakeGio(settings={(hk.LIST_SCHEMA_ID, None): media})
        _patch_scan(monkeypatch, gio)
        reports = hk.scan_conflicts("<Alt>F4")
        conflicts = [r for r in reports if r.status == hk.STATUS_CONFLICT]
        assert [c.source for c in conflicts] == [
            f"{hk.LIST_SCHEMA_ID}:good"
        ]
        # The path list produced no unknown noise:
        assert not any(r.status == hk.STATUS_UNKNOWN for r in reports)


class TestCf03LeanuxSelfMatch:
    def test_matching_leanux_entry_reports_leanux(self, monkeypatch):
        _patch_scan(
            monkeypatch, _populated_gio([_leanux_entry(BASE + "custom2/")])
        )
        reports = hk.scan_conflicts("<Super>k")
        assert len(reports) == 1
        report = reports[0]
        assert report.status == hk.STATUS_LEANUX
        assert report.source == (
            "custom-keybindings/custom2 (command: /usr/bin/leanux-gui)"
        )
        assert report.accelerator == "<Super>k"

    def test_matching_foreign_entry_reports_conflict(self, monkeypatch):
        _patch_scan(
            monkeypatch,
            _populated_gio(
                [
                    (
                        BASE + "custom1/",
                        {
                            "name": "Other",
                            "binding": "<Super>k",
                            "command": "/usr/bin/other-tool",
                        },
                    )
                ]
            ),
        )
        reports = hk.scan_conflicts("<Super>k")
        assert len(reports) == 1
        assert reports[0].status == hk.STATUS_CONFLICT
        assert reports[0].source == (
            "custom-keybindings/custom1 (command: /usr/bin/other-tool)"
        )

    def test_matching_entry_with_empty_command_is_conflict(self, monkeypatch):
        _patch_scan(
            monkeypatch,
            _populated_gio(
                [
                    (BASE + "custom0/", {"binding": "<Super>k", "command": ""}),
                ]
            ),
        )
        reports = hk.scan_conflicts("<Super>k")
        assert [r.status for r in reports] == [hk.STATUS_CONFLICT]
        assert reports[0].source == "custom-keybindings/custom0"


class TestCf04ScanLevelUnparseableValues:
    def test_per_key_unknown_and_scan_continues(self, monkeypatch):
        wm = FakeSettings(
            {
                "broken": ["<Super>notakey", "@@@"],
                "good": ["<Alt>F4"],
                "unbound": [""],
            }
        )
        gio = FakeGio(settings={(_WM, None): wm})
        _patch_scan(monkeypatch, gio)
        reports = hk.scan_conflicts("<Alt>F4")
        # Scan continues: the parseable match is still reported.
        conflicts = [r for r in reports if r.status == hk.STATUS_CONFLICT]
        assert [c.source for c in conflicts] == [f"{_WM}:good"]
        # One unknown report per unparseable element, detail names the value.
        unknowns = [r for r in reports if r.status == hk.STATUS_UNKNOWN]
        assert {u.source for u in unknowns} == {f"{_WM}:broken"}
        assert len(unknowns) == 2
        details = " | ".join(u.detail for u in unknowns)
        assert "<Super>notakey" in details and "@@@" in details
        assert hk.aggregate_verdict(reports) == hk.STATUS_CONFLICT

    def test_parseable_empty_value_is_a_dead_binding_not_unknown(self, monkeypatch):
        """GTK parses '' as (True, 0, 0) — 'no binding' (verified,
        gtkaccelgroup.c). It can never collide and is not an uncertainty."""
        wm = FakeSettings({"unbound": [""]})
        gio = FakeGio(settings={(_WM, None): wm})
        _patch_scan(monkeypatch, gio)
        reports = hk.scan_conflicts("<Alt>F4")
        assert [r.status for r in reports] == [hk.STATUS_NO_CONFLICT_FOUND]

    def test_modifier_only_stored_value_is_a_dead_binding(self, monkeypatch):
        """'<Super>' parses successfully with keyval 0 — dead in real GNOME
        (mutter cannot bind it); the scan must not claim an unknown."""
        wm = FakeSettings({"dead": ["<Super>"], "good": ["<Alt>F4"]})
        gio = FakeGio(settings={(_WM, None): wm})
        _patch_scan(monkeypatch, gio)
        reports = hk.scan_conflicts("<Alt>F4")
        assert [r.status for r in reports] == [hk.STATUS_CONFLICT]
        assert reports[0].source == f"{_WM}:good"

    def test_unparseable_custom_binding_yields_unknown(self, monkeypatch):
        _patch_scan(
            monkeypatch,
            _populated_gio(
                [
                    (
                        BASE + "custom0/",
                        {
                            "name": "Leanux",
                            "binding": "@@@",
                            "command": "leanux-gui",
                        },
                    )
                ]
            ),
        )
        reports = hk.scan_conflicts("<Alt>F4")
        unknowns = [r for r in reports if r.status == hk.STATUS_UNKNOWN]
        assert len(unknowns) == 1
        assert unknowns[0].source == (
            "custom-keybindings/custom0 (command: leanux-gui)"
        )
        assert "@@@" in unknowns[0].detail


class TestCf05EnvironmentUnavailable:
    def test_gtk_unavailable_yields_single_unknown(self, monkeypatch):
        def _raise():
            raise hk.SchemaUnavailableError("GI nicht verfügbar: kein PyGObject")

        monkeypatch.setattr(hk, "_gtk", _raise)
        _patch_gio(monkeypatch, FakeGio())
        reports = hk.scan_conflicts("<Super>k")
        assert len(reports) == 1
        assert reports[0].status == hk.STATUS_UNKNOWN
        assert reports[0].source is None
        assert "GI nicht verfügbar" in reports[0].detail

    def test_gio_unavailable_yields_unknown_per_surface(self, monkeypatch):
        def _raise():
            raise hk.SchemaUnavailableError("GI nicht verfügbar")

        monkeypatch.setattr(hk, "_gio", _raise)
        _patch_gtk(monkeypatch, FakeGtk())
        reports = hk.scan_conflicts("<Super>k")
        # Two unevaluable surfaces (curated schemas + custom bindings):
        assert len(reports) == 2
        assert all(r.status == hk.STATUS_UNKNOWN for r in reports)
        assert {r.source for r in reports} == {None, "custom-keybindings"}

    def test_target_never_raises_on_environment(self, monkeypatch):
        def _raise():
            raise hk.SchemaUnavailableError("GI nicht verfügbar")

        monkeypatch.setattr(hk, "_gtk", _raise)
        _patch_gio(monkeypatch, FakeGio())
        # Must not raise SchemaUnavailableError (CF-05):
        reports = hk.scan_conflicts("<Super>k")
        assert reports[0].status == hk.STATUS_UNKNOWN


    def test_unparseable_target_raises_accelerator_parse_error(self, monkeypatch):
        _patch_scan(monkeypatch, _stock_42_gio())
        with pytest.raises(hk.AcceleratorParseError) as excinfo:
            hk.scan_conflicts("<Super>notakey")
        assert "<Super>notakey" in str(excinfo.value)
        # Modifier-only targets are equally a caller input error:
        with pytest.raises(hk.AcceleratorParseError):
            hk.scan_conflicts("<Super>")






class TestProgrammingErrorsPropagate:
    """Python helper errors must propagate instead of becoming scan uncertainty."""

    def test_name_error_in_candidate_helper_propagates(self, monkeypatch):
        """Review repro: a NameError raised by the Python candidate helper
        propagates instead of becoming per-schema `unknown` reports."""

        def _broken(value):
            raise NameError("programming bug in helper")

        monkeypatch.setattr(hk, "_candidates_from_value", _broken)
        _patch_scan(monkeypatch, _stock_42_gio())
        with pytest.raises(NameError):
            hk.scan_conflicts("<Alt>F4")

    def test_name_error_in_lookup_helper_propagates(self, monkeypatch):
        """A bug in schema lookup is not classified as a missing schema."""

        def _broken(gio, schema_id):
            raise NameError("programming bug in lookup helper")

        monkeypatch.setattr(hk, "_lookup_schema", _broken)
        _patch_scan(monkeypatch, FakeGio())
        with pytest.raises(NameError):
            hk.scan_conflicts("<Alt>F4")

    def test_generic_runtime_error_is_not_a_backend_failure(self, monkeypatch):
        """A Python RuntimeError is not a reported GSettings read failure."""

        def _broken(value):
            raise RuntimeError("plain python error, not a GError")

        monkeypatch.setattr(hk, "_candidates_from_value", _broken)
        _patch_scan(monkeypatch, _stock_42_gio())
        with pytest.raises(RuntimeError):
            hk.scan_conflicts("<Alt>F4")

    def test_name_error_in_custom_path_filter_propagates(self, monkeypatch):
        """Same guarantee for _scan_custom_bindings(): a helper bug around
        list_binding_paths()/the path filter is not masked."""

        def _broken(path):
            raise NameError("programming bug in path filter")

        monkeypatch.setattr(hk, "_is_plausible_binding_path", _broken)
        _patch_scan(
            monkeypatch, _populated_gio([_leanux_entry(BASE + "custom0/")])
        )
        with pytest.raises(NameError):
            hk.scan_conflicts("<Alt>F4")


class TestCf06QualifiedNoConflictFound:
    def test_status_is_qualified_best_effort_never_free(self, monkeypatch):
        _patch_scan(monkeypatch, _stock_42_gio())
        reports = hk.scan_conflicts(hk.DEFAULT_ACCELERATOR)
        assert len(reports) == 1
        report = reports[0]
        # The status constant itself is the qualified wording — never "free":
        assert report.status == hk.STATUS_NO_CONFLICT_FOUND == "no-conflict-found"
        assert report.source is None
        assert report.accelerator == "<Alt><Super>space"
        # detail names the scanned set and the platform limit:
        assert "kuratierte Schemata" in report.detail
        assert "eigene Bindungspfade" in report.detail
        assert "Best-effort" in report.detail
        assert "keine Garantie" in report.detail


class TestCf07AltSpaceWindowMenu:
    def test_conflict_against_activate_window_menu(self, monkeypatch):
        _patch_scan(monkeypatch, _stock_42_gio())
        reports = hk.scan_conflicts("<Alt>space")
        assert hk.aggregate_verdict(reports) == hk.STATUS_CONFLICT
        conflicts = [r for r in reports if r.status == hk.STATUS_CONFLICT]
        assert [c.source for c in conflicts] == [
            f"{_WM}:activate-window-menu"
        ]


class TestCf08MissingCuratedSchema:
    def test_unknown_report_names_schema_and_aggregate_is_unknown(self, monkeypatch):
        missing = "org.gnome.shell.keybindings"
        known = tuple(s for s in hk.CANDIDATE_SCHEMAS if s != missing)
        gio = _stock_42_gio()
        # Rebuild the fake with the schema removed from the source only:
        gio = FakeGio(
            known_ids=(hk.SCHEMA_ID, hk.LIST_SCHEMA_ID, *known),
            settings=dict(gio.settings),
        )
        _patch_scan(monkeypatch, gio)
        reports = hk.scan_conflicts(hk.DEFAULT_ACCELERATOR)
        unknowns = [r for r in reports if r.status == hk.STATUS_UNKNOWN]
        assert len(unknowns) == 1
        assert unknowns[0].source == missing
        assert missing in unknowns[0].detail
        # Aggregate verdict is unknown — never no-conflict-found:
        assert hk.aggregate_verdict(reports) == hk.STATUS_UNKNOWN
        assert not any(
            r.status == hk.STATUS_NO_CONFLICT_FOUND for r in reports
        )

    def test_missing_custom_surface_schema_yields_unknown(self, monkeypatch):
        # Binding/list schema missing: custom surface cannot be read.
        wm = FakeSettings({"good": ["<Alt>F4"]})
        gio = FakeGio(
            known_ids=(*hk.CANDIDATE_SCHEMAS, hk.LIST_SCHEMA_ID),
            settings={(_WM, None): wm},
        )
        _patch_scan(monkeypatch, gio)
        reports = hk.scan_conflicts("<Alt>F4")
        unknowns = [r for r in reports if r.status == hk.STATUS_UNKNOWN]
        assert [u.source for u in unknowns] == ["custom-keybindings"]
        conflicts = [r for r in reports if r.status == hk.STATUS_CONFLICT]
        assert [c.source for c in conflicts] == [f"{_WM}:good"]


class TestCf09DefaultCandidate:
    def test_default_is_scanned_and_free_on_stock_defaults(self, monkeypatch):
        """The default candidate is scanned like any other accelerator —
        availability is never assumed (Section 5.4)."""
        _patch_scan(monkeypatch, _stock_42_gio())
        reports = hk.scan_conflicts(hk.DEFAULT_ACCELERATOR)
        assert len(reports) == 1
        assert reports[0].status == hk.STATUS_NO_CONFLICT_FOUND

    def test_user_requested_shift_super_space_conflicts(self, monkeypatch):
        _patch_scan(monkeypatch, _stock_42_gio())
        reports = hk.scan_conflicts("<Super><Shift>space")
        assert hk.aggregate_verdict(reports) == hk.STATUS_CONFLICT
        conflicts = [r for r in reports if r.status == hk.STATUS_CONFLICT]
        assert [c.source for c in conflicts] == [
            f"{_WM}:switch-input-source-backward"
        ]


class TestScanInvariants:
    def test_malformed_custom_entries_are_skipped_before_gio(self, monkeypatch):
        gio = _populated_gio([_leanux_entry(BASE + "custom0/", binding="<Alt>F4")])
        gio.settings[(hk.LIST_SCHEMA_ID, None)].values[hk.LIST_KEY] = [
            BASE + "custom0/",
            "",
            "custom1",
            BASE + "custom1//",
            "/org/other/custom2/",  # valid external path (empty binding → no report)
            BASE + "customX/",
            None,
        ]
        _patch_scan(monkeypatch, gio)
        reports = hk.scan_conflicts("<Alt>F4")
        # The only entry with matching content is the Leanux one → leanux
        # self-match:
        leanux = [r for r in reports if r.status == hk.STATUS_LEANUX]
        assert [r.source for r in leanux] == [
            "custom-keybindings/custom0 (command: /usr/bin/leanux-gui)"
        ]
        assert not any(r.status == hk.STATUS_UNKNOWN for r in reports)
        # Malformed entries (empty, bare, "//", None) were never handed to
        # Gio. Valid paths ARE probed — including the external one and the
        # non-canonical customX: gsd honors any syntactically valid listed
        # path (Phase-2 review finding 2); only slot allocation demands
        # canonical customN. Their empty bindings yield no report.
        assert set(gio.requested_paths) == {
            (hk.SCHEMA_ID, BASE + "custom0/"),
            (hk.SCHEMA_ID, "/org/other/custom2/"),
            (hk.SCHEMA_ID, BASE + "customX/"),
        }

    def test_scan_always_returns_non_empty_tuple(self, monkeypatch):
        gio = FakeGio(settings={(_WM, None): FakeSettings({})})
        _patch_scan(monkeypatch, gio)
        assert len(hk.scan_conflicts("<Alt>F4")) == 1
        assert len(hk.scan_conflicts(hk.DEFAULT_ACCELERATOR)) == 1

    def test_multiple_matches_all_reported(self, monkeypatch):
        wm = FakeSettings({"a": ["<Alt>F4"], "b": "<Alt>F4"})
        gio = FakeGio(settings={(_WM, None): wm})
        _patch_scan(monkeypatch, gio)
        reports = hk.scan_conflicts("<Alt>F4")
        conflicts = [r for r in reports if r.status == hk.STATUS_CONFLICT]
        assert {c.source for c in conflicts} == {f"{_WM}:a", f"{_WM}:b"}

    def test_normalized_target_in_every_report(self, monkeypatch):
        wm = FakeSettings({"close": ["<Shift><Super>space"]})
        gio = FakeGio(settings={(_WM, None): wm})
        _patch_scan(monkeypatch, gio)
        reports = hk.scan_conflicts("<Super><Shift>space")
        assert reports[0].accelerator == "<Shift><Super>space"


class TestExternalBindingPaths:
    """Phase-2 review finding 2: gsd does not enforce the canonical
    custom-keybindings prefix — init_kbd() passes every listed entry
    directly to media_key_new_for_path(), which calls
    g_settings_new_with_path() with the supplied path. Every syntactically
    valid listed path is therefore scanned and recognized; exact canonical
    customN matching remains exclusive to slot allocation."""

    EXTERNAL = "/org/foo/leanux/"
    EXTERNAL_LABEL = "custom-keybindings/org/foo/leanux"

    ROOT = "/"
    ROOT_LABEL = "custom-keybindings/"

    def test_root_path_is_valid_scanned_and_conflicts(self, monkeypatch):
        """Corrective review finding 2: GLib's path_is_valid() (glib
        2.72.0, gio/gsettings.c) accepts "/" — starts with '/', ends with
        '/', no '//', and no minimum length. The former len(path) >= 2
        restriction rejected a path g_settings_new_with_path() accepts.
        End-to-end: the root path is probed, and a matching accelerator
        stored there produces `conflict` with a source label naming it."""
        assert hk._is_valid_dconf_path(self.ROOT) is True
        assert hk._is_plausible_binding_path(self.ROOT) is True
        gio = _populated_gio(
            [
                (
                    self.ROOT,
                    {
                        "name": "Other",
                        "binding": "<Super>k",
                        "command": "/usr/bin/other-tool",
                    },
                )
            ]
        )
        _patch_scan(monkeypatch, gio)
        reports = hk.scan_conflicts("<Super>k")
        conflicts = [r for r in reports if r.status == hk.STATUS_CONFLICT]
        assert [c.source for c in conflicts] == [
            f"{self.ROOT_LABEL} (command: /usr/bin/other-tool)"
        ]
        # The root path reached Gio.Settings.new_with_path():
        assert (hk.SCHEMA_ID, self.ROOT) in gio.requested_paths
        assert hk.aggregate_verdict(reports) == hk.STATUS_CONFLICT

    def test_leanux_command_at_root_path_is_recognized(self, monkeypatch):
        """Corrective review finding 2, recognition half: a leanux-gui
        command stored at the root path is recognized by
        find_leanux_binding()/get_status() and reports `leanux`, not
        `conflict`, in the scan."""
        gio = _populated_gio([_leanux_entry(self.ROOT, binding="<Super>k")])
        _patch_scan(monkeypatch, gio)
        assert hk.find_leanux_binding() == (self.ROOT, "<Super>k")
        status = hk.get_status()
        assert status.configured is True
        assert status.path == self.ROOT
        assert status.accelerator == "<Super>k"
        reports = hk.scan_conflicts("<Super>k")
        assert len(reports) == 1
        assert reports[0].status == hk.STATUS_LEANUX
        assert reports[0].source == (
            f"{self.ROOT_LABEL} (command: /usr/bin/leanux-gui)"
        )

    def test_valid_external_path_is_scanned_and_conflicts(self, monkeypatch):
        """A valid external path is probed; a matching accelerator
        produces `conflict` with a source label naming the path."""
        gio = _populated_gio(
            [
                (
                    self.EXTERNAL,
                    {
                        "name": "Other",
                        "binding": "<Super>k",
                        "command": "/usr/bin/other-tool",
                    },
                )
            ]
        )
        _patch_scan(monkeypatch, gio)
        reports = hk.scan_conflicts("<Super>k")
        conflicts = [r for r in reports if r.status == hk.STATUS_CONFLICT]
        assert [c.source for c in conflicts] == [
            f"{self.EXTERNAL_LABEL} (command: /usr/bin/other-tool)"
        ]
        # The external path reached Gio.Settings.new_with_path():
        assert (hk.SCHEMA_ID, self.EXTERNAL) in gio.requested_paths
        assert hk.aggregate_verdict(reports) == hk.STATUS_CONFLICT

    def test_leanux_command_at_external_path_is_recognized(self, monkeypatch):
        """A leanux-gui command stored at a valid external path is
        recognized (find_leanux_binding) and reports `leanux`, not
        `conflict`, in the scan."""
        gio = _populated_gio([_leanux_entry(self.EXTERNAL, binding="<Super>k")])
        _patch_scan(monkeypatch, gio)
        assert hk.find_leanux_binding() == (self.EXTERNAL, "<Super>k")
        reports = hk.scan_conflicts("<Super>k")
        assert len(reports) == 1
        assert reports[0].status == hk.STATUS_LEANUX
        assert reports[0].source == (
            f"{self.EXTERNAL_LABEL} (command: /usr/bin/leanux-gui)"
        )

    def test_get_status_recognizes_leanux_at_external_path(self, monkeypatch):
        gio = _populated_gio([_leanux_entry(self.EXTERNAL, binding="<Super>k")])
        _patch_scan(monkeypatch, gio)
        status = hk.get_status()
        assert status.configured is True
        assert status.path == self.EXTERNAL
        assert status.accelerator == "<Super>k"
        assert status.normalized_accelerator == "<Super>k"
        assert [r.status for r in status.conflicts] == [hk.STATUS_LEANUX]

    def test_invalid_paths_still_rejected_before_gio(self, monkeypatch):
        """Finding 2 explicitly requires keeping path validation: invalid
        GSettings paths must still be rejected before Gio — only the valid
        entries (canonical and external) reach new_with_path()."""
        gio = _populated_gio([_leanux_entry(BASE + "custom1/", binding="<Alt>k")])
        gio.settings[(hk.LIST_SCHEMA_ID, None)].values[hk.LIST_KEY] = [
            "/org/foo/leanux//",  # consecutive slash
            "/org/foo/leanux",  # no trailing slash
            "org/foo/leanux/",  # not absolute
            "",  # filtered by list_binding_paths
            None,  # filtered by list_binding_paths
            self.EXTERNAL,  # valid external → probed
            BASE + "custom1/",  # valid canonical → probed, Leanux entry
        ]
        _patch_scan(monkeypatch, gio)
        assert hk.find_leanux_binding() == (BASE + "custom1/", "<Alt>k")
        assert gio.requested_paths == [
            (hk.SCHEMA_ID, self.EXTERNAL),
            (hk.SCHEMA_ID, BASE + "custom1/"),
        ]


class TestAggregateVerdict:
    @staticmethod
    def _report(status):
        return hk.ConflictReport(
            accelerator="x", status=status, source=None, detail=None
        )

    def test_precedence_conflict_over_unknown_over_leanux(self):
        assert hk.aggregate_verdict(
            (self._report("unknown"), self._report("conflict"))
        ) == "conflict"
        assert hk.aggregate_verdict(
            (self._report("leanux"), self._report("unknown"))
        ) == "unknown"
        assert hk.aggregate_verdict(
            (self._report("no-conflict-found"), self._report("leanux"))
        ) == "leanux"
        assert hk.aggregate_verdict((self._report("no-conflict-found"),)) == (
            "no-conflict-found"
        )

    def test_full_tuple_collapses_to_conflict(self):
        reports = tuple(
            self._report(status)
            for status in ("leanux", "unknown", "no-conflict-found", "conflict")
        )
        assert hk.aggregate_verdict(reports) == "conflict"

    def test_empty_tuple_is_a_programming_error(self):
        with pytest.raises(ValueError):
            hk.aggregate_verdict(())

    def test_bogus_status_is_a_programming_error(self):
        with pytest.raises(ValueError):
            hk.aggregate_verdict((self._report("bogus"),))

    def test_mixed_validity_raises_value_error_regardless_of_precedence(self):
        """Phase-2 review finding 3: the complete status set is validated
        before precedence — a bogus status must raise ValueError even when
        a higher-precedence valid status is present (previously
        `conflict` masked it)."""
        for valid in ("conflict", "unknown", "leanux", "no-conflict-found"):
            with pytest.raises(ValueError):
                hk.aggregate_verdict((self._report("bogus"), self._report(valid)))
            with pytest.raises(ValueError):
                hk.aggregate_verdict((self._report(valid), self._report("bogus")))
            with pytest.raises(ValueError):
                hk.aggregate_verdict(
                    (
                        self._report("no-conflict-found"),
                        self._report(valid),
                        self._report("bogus"),
                    )
                )

    def test_unhashable_invalid_status_raises_value_error_not_type_error(self):
        """Corrective review finding 4: type and membership are validated
        per report BEFORE any set of statuses is built — an unhashable
        bogus status raises ValueError (like every other invalid status),
        not TypeError, even next to a valid `conflict`."""
        with pytest.raises(ValueError) as excinfo:
            hk.aggregate_verdict((self._report("conflict"), self._report([])))
        assert "[]" in str(excinfo.value)
        # Same guarantee for a non-string hashable status (e.g. an int):
        with pytest.raises(ValueError):
            hk.aggregate_verdict((self._report(42), self._report("leanux")))


class TestGetStatusConflictsWiring:
    def test_unparseable_binding_yields_unknown_not_crash(self, monkeypatch):
        _patch_scan(
            monkeypatch,
            _populated_gio(
                [
                    (
                        BASE + "custom0/",
                        {
                            "name": "Leanux",
                            "binding": "@@@",
                            "command": "leanux-gui",
                        },
                    )
                ]
            ),
        )
        status = hk.get_status()
        assert status.configured is True
        assert status.normalized_accelerator is None
        assert len(status.conflicts) == 1
        assert status.conflicts[0].status == hk.STATUS_UNKNOWN
        assert "@@@" in status.conflicts[0].detail

    def test_conflicting_own_accelerator_shows_conflict_verdict(self, monkeypatch):
        """A configured binding whose accelerator is ALSO taken elsewhere
        (e.g. hand-copied stock default) reports both surfaces."""
        gio = _stock_42_gio()
        list_settings = gio.settings_for(hk.LIST_SCHEMA_ID, None)
        list_settings.values[hk.LIST_KEY] = [BASE + "custom0/"]
        gio.settings[(hk.SCHEMA_ID, BASE + "custom0/")] = FakeSettings(
            {
                "name": "Leanux",
                "binding": "<Super>space",
                "command": "leanux-gui",
            }
        )
        _patch_scan(monkeypatch, gio)
        status = hk.get_status()
        assert status.configured is True
        statuses = [r.status for r in status.conflicts]
        assert hk.STATUS_CONFLICT in statuses
        assert hk.STATUS_LEANUX in statuses
        assert hk.aggregate_verdict(status.conflicts) == hk.STATUS_CONFLICT



class TestGSettingsReadContract:
    def test_summary_discloses_backend_visibility_limit(self, monkeypatch):
        _patch_scan(monkeypatch, _stock_42_gio())
        report, = hk.scan_conflicts(hk.DEFAULT_ACCELERATOR)
        assert report.status == hk.STATUS_NO_CONFLICT_FOUND
        assert "von GSettings gelieferten Werten" in report.detail
        assert "Backend-Zustand" in report.detail
        assert "Standardwerte" in report.detail

    def test_real_gi_read_methods_do_not_throw_gerror(self):
        Gio = pytest.importorskip("gi.repository.Gio")
        for owner, names in (
            (Gio.SettingsSchemaSource, ("get_default", "lookup")),
            (Gio.Settings, ("new", "list_keys", "get_value", "get_string", "get_strv")),
        ):
            for name in names:
                assert not getattr(owner, name).can_throw_gerror(), name

    def test_real_memory_backend_returns_schema_defaults(self):
        Gio = pytest.importorskip("gi.repository.Gio")
        source = Gio.SettingsSchemaSource.get_default()
        schema = source.lookup(hk.LIST_SCHEMA_ID, True) if source else None
        if schema is None:
            pytest.skip("GNOME media-keys schema unavailable")
        settings = Gio.Settings.new_full(schema, Gio.memory_settings_backend_new(), None)
        assert settings.get_user_value(hk.LIST_KEY) is None
        assert settings.get_value(hk.LIST_KEY).equal(
            schema.get_key(hk.LIST_KEY).get_default_value()
        )
        assert settings.get_strv(hk.LIST_KEY) == settings.get_value(hk.LIST_KEY).unpack()
