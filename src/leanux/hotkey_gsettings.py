"""GSettings-based GNOME hotkey integration for Leanux QuickCommand.

Gio and Gtk are imported lazily. Phase 2 scans the effective values returned
by GSettings. Its read APIs do not expose recoverable GError failures:
missing backend values fall back to schema defaults without a failure flag.
An unknown report describes observable uncertainty (missing GI/schema or
an unparseable returned binding), not verified backend health. Programming
errors propagate. Setup/removal remain Phase 3 work.

Source documentation is English; user-facing diagnostics are German.
"""

import os
import re
import shlex
from collections.abc import Iterator
from dataclasses import dataclass

from leanux.errors import LeanuxError

DEFAULT_ACCELERATOR = "<Super><Alt>space"
DEFAULT_COMMAND_BASENAME = "leanux-gui"  # recognition + default command

SCHEMA_ID = "org.gnome.settings-daemon.plugins.media-keys.custom-keybinding"
LIST_SCHEMA_ID = "org.gnome.settings-daemon.plugins.media-keys"
LIST_KEY = "custom-keybindings"
# Canonical allocation base for next_free_binding_path(). gnome-settings-
# daemon does NOT require this prefix when probing: init_kbd() passes every
# listed entry directly to media_key_new_for_path(), which calls
# g_settings_new_with_path() with the supplied path (verified,
# gsd-media-keys-manager.c — Phase-2 review finding 2). Scanning and
# recognition therefore accept any syntactically valid listed path.
BINDING_BASE_PATH = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/"
LEANUX_COMMAND_BASENAMES = (DEFAULT_COMMAND_BASENAME,)
BINDING_NAME = "Leanux QuickCommand"  # value of the "name" key (Phase 3, Section 4.4)

# Curated scan list (Section 5.2); all of them exist on a GNOME 42+ session.
# A missing schema is abnormal and leads to an "unknown" report with refusal
# in Phase 2 — never to silently skipping the surface.
CANDIDATE_SCHEMAS: tuple[str, ...] = (
    "org.gnome.desktop.wm.keybindings",
    "org.gnome.mutter.keybindings",
    "org.gnome.mutter",
    "org.gnome.shell.keybindings",
    "org.gnome.settings-daemon.plugins.media-keys",
)

# ConflictReport.status is deliberately four-valued (Section 5.3):
STATUS_CONFLICT = "conflict"
STATUS_LEANUX = "leanux"
STATUS_NO_CONFLICT_FOUND = "no-conflict-found"
STATUS_UNKNOWN = "unknown"

# Aggregate verdict precedence (Section 5.3): conflict beats uncertainty,
# uncertainty beats a leanux self-match, and only a fully clean, fully
# complete scan yields the qualified no-conflict-found summary.
VERDICT_PRECEDENCE = (
    STATUS_CONFLICT,
    STATUS_UNKNOWN,
    STATUS_LEANUX,
    STATUS_NO_CONFLICT_FOUND,
)

# Frozenset view of the same four values — O(1) membership for the verdict
# validation (corrective review finding 4: type and membership are checked
# per report BEFORE any set of report statuses is built, so an unhashable
# bogus status cannot raise TypeError instead of ValueError).
VALID_STATUSES = frozenset(VERDICT_PRECEDENCE)


class HotkeyError(LeanuxError):
    """Base exception of the hotkey management."""


class SchemaUnavailableError(HotkeyError):
    """GSettings schema missing or GI (Gio/Gtk) unusable."""


class AcceleratorParseError(HotkeyError):
    """Accelerator string is not parseable."""


class ShortcutConflictError(HotkeyError):
    """Registration refused: conflict or uncertain conflict check."""


class ExecutableNotFoundError(HotkeyError):
    """Command (leanux-gui) is not resolvable via PATH."""


class RegistrationError(HotkeyError):
    """Write failed or read-back verification mismatch."""


# Cache of the lazy accessors (only successful imports are cached).
_GIO_MODULE = None
_GTK_MODULE = None


def _gio():
    """Load gi.repository.Gio on first call, cache it, and return it.

    Never executed at module import time. Without PyGObject a controlled
    SchemaUnavailableError with a German diagnostic is raised instead of an
    import error at call sites that do not expect one (F1).
    """
    global _GIO_MODULE
    if _GIO_MODULE is None:
        try:
            from gi.repository import Gio
        except (ImportError, ValueError) as exc:
            raise SchemaUnavailableError(f"GI nicht verfügbar: {exc}") from exc
        _GIO_MODULE = Gio
    return _GIO_MODULE


def _gtk():
    """Load gi.repository.Gtk (4.0) on first call, cache it, and return it.

    gi.require_version("Gtk", "4.0") runs before the repository import; a
    ValueError (wrong Gtk version installed) is translated into
    SchemaUnavailableError exactly like an ImportError.
    """
    global _GTK_MODULE
    if _GTK_MODULE is None:
        try:
            import gi

            gi.require_version("Gtk", "4.0")
            from gi.repository import Gtk
        except (ImportError, ValueError) as exc:
            raise SchemaUnavailableError(f"GI nicht verfügbar: {exc}") from exc
        _GTK_MODULE = Gtk
    return _GTK_MODULE



@dataclass(frozen=True)
class ConflictReport:
    """Single result of a conflict check (four-valued, Section 5.3)."""

    accelerator: str  # canonical form of the accelerator that was scanned
    status: str  # one of the STATUS_* constants above
    source: str | None  # e.g. "org.gnome.desktop.wm.keybindings:close"
    detail: str | None  # plain-text explanation / reason for "unknown"


@dataclass(frozen=True)
class HotkeyStatus:
    """Status of the Leanux hotkey (answer of get_status())."""

    configured: bool
    path: str | None  # e.g. ".../custom-keybindings/custom3/"
    accelerator: str | None  # raw stored "binding" value
    normalized_accelerator: str | None  # canonical, None if unparseable
    name: str | None
    command: str | None  # stored value (absolute when registered by us)
    conflicts: tuple[ConflictReport, ...]


def _lookup_schema(gio, schema_id: str):
    """Return the schema from the default source, or None when unavailable."""
    source = gio.SettingsSchemaSource.get_default()
    if source is None:
        return None
    return source.lookup(schema_id, True)


def schema_available(schema_id: str = SCHEMA_ID) -> bool:
    """True when the schema is found in the default schema source.

    Checked in Python before any Gio.Settings is constructed:
    new()/new_with_path() on an unknown schema id aborts the process with a
    GLib fatal error ("Settings schema … is not installed") — the
    availability check must therefore always run first (Section 4.2).
    Without GI, False is reported instead of propagating an error.
    """
    try:
        gio = _gio()
    except SchemaUnavailableError:
        return False
    return _lookup_schema(gio, schema_id) is not None


def _parse_accelerator(value: str) -> tuple[int, int] | None:
    """(keyval, modifier-mask) pair of a GTK accelerator string, or None.

    Wraps Gtk.accelerator_parse() (Section 5.1, verified against
    gtkaccelgroup.c, GTK 4 gtk-4-6 branch): GTK reports a parse failure as
    (False, 0, 0) — but it reports a modifier-only string such as "<Super>"
    as a *successful* parse with keyval 0 and a nonzero modifier mask, and
    the empty string as (True, 0, 0). A zero keyval is therefore rejected
    here regardless of the modifier mask: a modifier-only value cannot act
    as a binding and must never normalize into a displayable accelerator.
    """
    gtk = _gtk()
    success, keyval, mods = gtk.accelerator_parse(value)
    if not success or keyval == 0:
        return None
    return keyval, mods


def normalize_accelerator(value: str) -> str | None:
    """Canonical form of a GTK accelerator string, or None when unusable.

    Comparison happens on the parsed (keyval, mods) pair, never on the
    string; the canonical spelling follows Gtk.accelerator_name()'s fixed
    modifier order (Shift, Control, Alt, Meta, Super, Hyper — verified in
    gtkaccelgroup.c), so "<Super><Alt>space" and "<Alt><Super>space"
    normalize to the same form. Unusable inputs (unparseable strings,
    modifier-only accelerators like "<Super>", the empty string) return
    None — see _parse_accelerator().
    """
    pair = _parse_accelerator(value)
    if pair is None:
        return None
    return _gtk().accelerator_name(*pair)


def _ensure_binding_schema() -> None:
    """Raise SchemaUnavailableError when the binding schema does not exist.

    Every GSettings access path starts with this check (Section 4.2); the
    list schema ships in the same schema file as the binding schema and
    cannot be missing in isolation (O-7).
    """
    if not schema_available(SCHEMA_ID):
        raise SchemaUnavailableError(
            f"GSettings-Schema nicht gefunden: {SCHEMA_ID}. "
            "Ist eine GNOME-Sitzung mit gnome-settings-daemon installiert?"
        )


def _list_settings():
    """Settings for the fixed list schema (custom-keybindings, Section 4.2)."""
    return _gio().Settings.new(LIST_SCHEMA_ID)


def _binding_settings(path: str):
    """Settings for the relocatable binding schema at the given path.

    Relocatable schemas require new_with_path(); the path must be absolute
    and end with "/".
    """
    return _gio().Settings.new_with_path(SCHEMA_ID, path)


def _is_valid_dconf_path(path: str) -> bool:
    """True if `path` satisfies GLib's own rules for settings paths.

    Mirrors path_is_valid() in gio/gsettings.c — verified against GLib
    2.72.0 (the GNOME 42 platform floor): the path must be a string that
    starts with "/", ends with "/" and contains no "//". There is no
    minimum length beyond that: "/" itself satisfies all three rules and
    is accepted by g_settings_new_with_path() (corrective review finding
    2 — the former len(path) >= 2 restriction wrongly rejected a path
    GLib accepts). A malformed list entry must never reach
    Gio.Settings.new_with_path() at all.
    """
    return (
        isinstance(path, str)
        and path.startswith("/")
        and path.endswith("/")
        and "//" not in path
    )


def _is_plausible_binding_path(path: str) -> bool:
    """True if `path` may be probed with the relocatable binding schema.

    General dconf validity only (Phase-2 review finding 2, superseding the
    Phase-1 prefix requirement): gnome-settings-daemon does not enforce the
    canonical prefix — init_kbd() reads every entry from custom-keybindings
    and passes each path directly to media_key_new_for_path(), which calls
    g_settings_new_with_path() with the supplied path (verified,
    gsd-media-keys-manager.c). A valid external path such as
    "/org/foo/leanux/" therefore carries a live binding and must be scanned
    and recognized. Syntactically invalid entries (consecutive slashes,
    missing slashes, non-absolute, non-string) are still rejected before
    any Gio.Settings.new_with_path() call. The root path "/" is GLib-valid
    (no minimum length in path_is_valid(), GLib 2.72.0) and is probed like
    any other listed path (corrective review finding 2). Slot *allocation*
    keeps exact canonical customN matching (_binding_slot, Phase-1 review
    finding 3).
    """
    return _is_valid_dconf_path(path)


def _command_basename(command: str) -> str | None:
    """Basename of the first shlex token; None for unreadable values."""
    try:
        parts = shlex.split(command)
    except ValueError:
        return None
    if not parts:
        return None
    return os.path.basename(parts[0])


def list_binding_paths() -> list[str]:
    """Return the stored custom-keybindings list paths.

    Empty/None entries inside the list (possible on some systems,
    Section 4.3) are filtered but never removed from dconf by us. Entries
    are returned as stored; probe sites validate each path before any
    Gio.Settings.new_with_path() call.
    """
    _ensure_binding_schema()
    raw = _list_settings().get_strv(LIST_KEY)
    return [path for path in raw if isinstance(path, str) and path]


def find_leanux_binding() -> tuple[str, str] | None:
    """First list entry whose command is leanux-gui; (path, binding) or None.

    Recognition happens via the command basename (after shlex.split), so
    both absolute paths written by us and hand-written bare "leanux-gui"
    entries are recognized — even when name/binding were renamed by the
    user. Entries are skipped, never repaired (Section 3.1). Every
    syntactically valid listed path is probed — including external paths
    outside BINDING_BASE_PATH, which gsd honors equally (Phase-2 review
    finding 2).
    """
    _ensure_binding_schema()
    for path in list_binding_paths():
        # new_with_path() with a syntactically invalid path would trip a
        # GLib critical (and an unknown schema id aborts the process);
        # invalid paths must never trigger GLib critical diagnostics — validated
        # skip first.
        if not _is_plausible_binding_path(path):
            continue
        settings = _binding_settings(path)
        command = settings.get_string("command")
        if not command:
            continue
        basename = _command_basename(command)
        if basename is not None and basename in LEANUX_COMMAND_BASENAMES:
            return (path, settings.get_string("binding"))
    return None


# Exact slot identifier: canonical decimal, no leading zeros — the only
# spelling GNOME Settings ever writes (review finding 3).
_CUSTOM_SLOT_PATTERN = re.compile(r"custom(0|[1-9][0-9]*)\Z")


def _binding_slot(entry: object) -> int | None:
    """Slot number of a custom-keybindings list entry, or None.

    Exact matching only (Phase-1 review finding 3): a bare canonical
    "customN" identifier or the corresponding full gnome-settings-daemon
    binding path (base prefix + "customN/") occupies a slot. Anything
    else — "mycustom3", unrelated paths that merely end in "customN"
    (e.g. "/foo/bar/custom3/"), "custom03", a bare "custom3/" without the
    base prefix, non-strings — does not occupy a slot and is ignored.
    """
    if not isinstance(entry, str):
        return None
    candidate = entry
    if entry.startswith(BINDING_BASE_PATH):
        candidate = entry[len(BINDING_BASE_PATH):]
        if not candidate.endswith("/"):
            return None
        candidate = candidate[:-1]
    if _CUSTOM_SLOT_PATTERN.fullmatch(candidate) is None:
        return None
    return int(candidate[6:])


def next_free_binding_path(existing: list[str]) -> str:
    """Lowest free customN path, with base prefix and trailing "/".

    Slot detection uses exact matching (Phase-1 review finding 3): only
    bare canonical "customN" identifiers and their corresponding full
    gnome-settings-daemon binding paths occupy a slot. Non-canonical or
    foreign entries, empty/None values and unrelated paths are ignored and
    never modified (Section 4.3). Coexists with GNOME Settings' own
    entries, which follow the same convention. External but valid binding
    paths (Phase-2 review finding 2) never occupy a slot — allocation
    writes canonical paths only.
    """
    used: set[int] = set()
    for entry in existing:
        slot = _binding_slot(entry)
        if slot is not None:
            used.add(slot)
    number = 0
    while number in used:
        number += 1
    return BINDING_BASE_PATH + f"custom{number}/"


def get_status() -> HotkeyStatus:
    """Status of the Leanux hotkey for --hotkey-status (Phase 4).

    The configured fields describe the first recognized Leanux binding
    (find_leanux_binding()); `conflicts` carries scan_conflicts() over the
    stored binding (four-valued reports, Section 5.3). A stored binding
    that cannot be parsed cannot be scanned: one whole-scan `unknown`
    report is returned instead of failing the status query (CF-04
    semantics at the whole-scan level). An unconfigured status carries an
    empty conflicts tuple. Without GI/schema a SchemaUnavailableError is
    raised; the CLI maps that to exit code 2 (Section 7).
    """
    _ensure_binding_schema()
    found = find_leanux_binding()
    if found is None:
        return HotkeyStatus(
            configured=False,
            path=None,
            accelerator=None,
            normalized_accelerator=None,
            name=None,
            command=None,
            conflicts=(),
        )
    path, binding = found
    settings = _binding_settings(path)
    normalized = normalize_accelerator(binding)
    try:
        conflicts = scan_conflicts(binding)
    except AcceleratorParseError:
        # A stored binding we cannot parse cannot be scanned: surface the
        # uncertainty instead of failing the status query (CF-04 semantics
        # at the whole-scan level).
        conflicts = (
            ConflictReport(
                accelerator=binding,
                status=STATUS_UNKNOWN,
                source=None,
                detail=(
                    f"Gespeicherter Wert '{binding}' kann nicht als "
                    "Tastenkombination geparst werden; keine Konfliktprüfung möglich."
                ),
            ),
        )
    return HotkeyStatus(
        configured=True,
        path=path,
        accelerator=binding,
        normalized_accelerator=normalized,
        name=settings.get_string("name"),
        command=settings.get_string("command"),
        conflicts=conflicts,
    )


def _candidates_from_value(value: object) -> Iterator[str]:
    """Accelerator candidate strings carried by one fetched GVariant.

    Pure re-shaping of an already retrieved value — no GSettings I/O and
    no exception handling (corrective review findings 1/3: the external
    get_value() read is performed per key by the scan; this helper only
    shapes the local value). Every key is iterated by the scan — binding
    keys are not reliably named "*binding*" (Section 5.2). 'as' arrays
    contribute each string element individually, 's' values contribute
    once; every other shape (int, bool, …) cannot carry an accelerator
    and is skipped.

    Unparseable candidates are deliberately delivered: the scan decides
    per candidate — parse failures become per-key "unknown" reports
    (CF-04, Section 5.3), values that GTK parses to a zero keyval (e.g.
    the empty string, i.e. "no binding") are skipped — instead of
    aborting the scan. get_type_string()/unpack() run on the local
    GVariant; a failure here is a Python-level bug and must propagate.
    """
    type_string = value.get_type_string()
    if type_string == "as":
        for element in value.unpack():
            if isinstance(element, str):
                yield element
    elif type_string == "s":
        candidate = value.unpack()
        if isinstance(candidate, str):
            yield candidate


# --- Phase 2: conflict scan (Specification Sections 5.2/5.3) -----------------


def _unknown_report(
    target_name: str, detail: str, source: str | None = None
) -> ConflictReport:
    """Unknown report for a surface that could not be evaluated."""
    return ConflictReport(
        accelerator=target_name, status=STATUS_UNKNOWN, source=source, detail=detail
    )




def _custom_binding_label(path: str, command: str) -> str:
    """Report source label for a custom binding, e.g.
    "custom-keybindings/custom3 (command: /usr/bin/leanux-gui)" (Section 5.3).
    Only called for paths that passed _is_plausible_binding_path().
    Canonical paths render the customN slot; external but valid paths
    render the full stored path after the surface prefix (Phase-2 review
    finding 2), e.g. "custom-keybindings/org/foo/leanux (command: …)";
    the root path "/" renders as "custom-keybindings/" (empty stripped
    suffix, corrective review finding 2)."""
    if path.startswith(BINDING_BASE_PATH):
        slot = path[len(BINDING_BASE_PATH):].rstrip("/")
    else:
        slot = path.strip("/")
    label = f"custom-keybindings/{slot}"
    if command:
        label += f" (command: {command})"
    return label


def _classify_stored_candidate(
    source_label: str,
    candidate: str,
    keyval: int,
    mods: int,
    target_name: str,
) -> ConflictReport | None:
    """Classify one stored accelerator candidate against the scan target.

    Returns None for candidates that cannot occupy an accelerator: GTK
    parses the empty string as (True, 0, 0) — "no binding" — and a parse
    with keyval 0 (modifier-only values) is equally dead, verified in
    gtkaccelgroup.c (Section 5.1). Returns an unknown report for parse
    failures (CF-04) and a conflict report for a (keyval, mods) match.
    """
    try:
        parsed = _parse_accelerator(candidate)
    except SchemaUnavailableError as exc:
        # Defensive: the target parse in scan_conflicts() has already loaded
        # Gtk; reaching this means GI disappeared mid-scan — report unknown
        # instead of raising (scan_conflicts must not raise on environment
        # problems).
        return _unknown_report(
            target_name, f"Konfliktprüfung unvollständig: {exc}", source=source_label
        )
    if parsed is None:
        if _raw_parse_failed(candidate):
            return _unknown_report(
                target_name,
                f"Gespeicherter Wert '{candidate}' in {source_label} kann nicht "
                "als Tastenkombination geparst werden.",
                source=source_label,
            )
        return None  # parseable but zero keyval: dead binding, cannot collide
    if parsed == (keyval, mods):
        return ConflictReport(
            accelerator=target_name,
            status=STATUS_CONFLICT,
            source=source_label,
            detail=None,
        )
    return None


def _raw_parse_failed(candidate: str) -> bool:
    """True if GTK's raw parse of `candidate` failed outright (False, 0, 0).

    Distinguishes genuine parse failures (unknown reports, CF-04) from
    GTK's parseable-but-empty values (success with keyval 0, e.g. "" or
    modifier-only strings), which are dead bindings and are skipped.
    Precondition: the Gtk module is already loaded (the scan target parse
    ran first), so this second raw parse cannot newly fail on GI.
    """
    success, _, _ = _gtk().accelerator_parse(candidate)
    return not success


def scan_conflicts(accelerator: str) -> tuple[ConflictReport, ...]:
    """Scan effective GSettings values for the requested accelerator.

    Return matches, observable unknowns, or one qualified no-conflict-found
    summary. GSettings silently substitutes defaults for unavailable backend
    values; this scan cannot certify backend health or detect that fallback.
    Missing GI/schema and unparseable returned bindings produce unknown.
    Invalid target input raises AcceleratorParseError; programming errors
    propagate. No settings are written.
    """
    try:
        target = _parse_accelerator(accelerator)
    except SchemaUnavailableError as exc:
        return (_unknown_report(accelerator, f"Konfliktprüfung unvollständig: {exc}"),)
    if target is None:
        raise AcceleratorParseError(
            f"Ungültige Tastenkombination: '{accelerator}' ist nicht parsebar."
        )
    keyval, mods = target
    target_name = _gtk().accelerator_name(keyval, mods)
    reports: list[ConflictReport] = []
    curated_reports, evaluated = _scan_curated_schemas(keyval, mods, target_name)
    reports.extend(curated_reports)
    custom_reports, probed = _scan_custom_bindings(keyval, mods, target_name)
    reports.extend(custom_reports)
    if not reports:
        reports.append(
            ConflictReport(
                accelerator=target_name,
                status=STATUS_NO_CONFLICT_FOUND,
                source=None,
                detail=(
                    f"Geprüfte Oberflächen: {evaluated} kuratierte Schemata und "
                    f"{probed} eigene Bindungspfade. Keine Kollision in den "
                    "von GSettings gelieferten Werten gefunden; "
                    "Best-effort-Prüfung, keine Garantie. Backend-Zustand und "
                    "stille Rückfälle auf Standardwerte sind nicht prüfbar."
                ),
            )
        )
    return tuple(reports)


def aggregate_verdict(reports: tuple[ConflictReport, ...]) -> str:
    """Aggregate verdict per Section 5.3 precedence.

    conflict > unknown > leanux > no-conflict-found. The complete set of
    status values is validated before precedence is applied (Phase-2
    review finding 3; corrective review finding 4): type and membership
    are checked per report BEFORE any set of statuses is built, so every
    invalid status — non-strings and unhashable values included — raises
    ValueError regardless of the other entries; a bogus report can never
    hide behind a higher-precedence valid one. Raises ValueError on an
    empty tuple as well — a programming error, not an environment
    condition: scan_conflicts() always returns a non-empty tuple of
    four-state reports. A report without a `status` attribute (not a
    ConflictReport) still fails with AttributeError — also a programming
    error.
    """
    present: set[str] = set()
    invalid: list[object] = []
    for report in reports:
        status = report.status
        if isinstance(status, str) and status in VALID_STATUSES:
            present.add(status)
        else:
            invalid.append(status)
    if invalid:
        # De-duplicated via repr so unhashable values cannot raise here.
        unique = list({repr(item): item for item in invalid}.values())
        raise ValueError(
            "Nicht auswertbare Konfliktberichte – ungültige Statuswerte: "
            f"{sorted(unique, key=repr)!r}"
        )
    for status in VERDICT_PRECEDENCE:
        if status in present:
            return status
    raise ValueError("Nicht auswertbare Konfliktberichte: leeres Tupel.")


def _scan_curated_schemas(
    keyval: int, mods: int, target_name: str
) -> tuple[list[ConflictReport], int]:
    """Scan the effective values of each curated schema.

    Missing schemas produce unknown. list_keys() enumerates schema keys;
    get_value() returns an effective value, including any default fallback.
    Neither operation exposes recoverable backend read errors.
    """
    reports: list[ConflictReport] = []
    evaluated = 0
    try:
        gio = _gio()
    except SchemaUnavailableError as exc:
        return (
            [_unknown_report(target_name, f"Konfliktprüfung unvollständig (kuratierte Schemata): {exc}")],
            evaluated,
        )
    for schema_id in CANDIDATE_SCHEMAS:
        schema = _lookup_schema(gio, schema_id)
        if schema is None:
            reports.append(
                _unknown_report(
                    target_name,
                    f"Schema fehlt in der Standard-Schemaquelle: {schema_id}. "
                    "Die Konfliktprüfung ist unvollständig.",
                    source=schema_id,
                )
            )
            continue
        skip_keys = (LIST_KEY,) if schema_id == LIST_SCHEMA_ID else ()
        settings = gio.Settings.new(schema_id)
        keys = settings.list_keys()
        evaluated += 1
        for key in keys:
            if key in skip_keys:
                continue
            value = settings.get_value(key)
            for candidate in _candidates_from_value(value):
                report = _classify_stored_candidate(
                    f"{schema_id}:{key}", candidate, keyval, mods, target_name
                )
                if report is not None:
                    reports.append(report)
    return reports, evaluated


def _scan_custom_bindings(
    keyval: int, mods: int, target_name: str
) -> tuple[list[ConflictReport], int]:
    """Scan every syntactically valid listed path, including external/root paths.

    A missing binding schema or unavailable Gio produces an unknown report.
    The list and binding getters return effective values; backend fallback
    cannot be distinguished from ordinary defaults. Matching Leanux commands
    report leanux; other matching commands report conflict.
    """
    reports: list[ConflictReport] = []
    probed = 0
    try:
        paths = list_binding_paths()
    except SchemaUnavailableError as exc:
        return (
            [
                _unknown_report(
                    target_name,
                    "Eigene Bindungspfade können nicht gelesen werden: "
                    f"{exc} Die Konfliktprüfung ist für eigene Bindungen unvollständig.",
                    source="custom-keybindings",
                )
            ],
            probed,
        )
    for path in paths:
        if not _is_plausible_binding_path(path):
            continue
        settings = _binding_settings(path)
        binding_value = settings.get_string("binding")
        command = settings.get_string("command")
        probed += 1
        label = _custom_binding_label(path, command)
        report = _classify_stored_candidate(label, binding_value, keyval, mods, target_name)
        if report is None:
            continue
        if report.status == STATUS_CONFLICT:
            basename = _command_basename(command)
            if basename is not None and basename in LEANUX_COMMAND_BASENAMES:
                report = ConflictReport(
                    accelerator=target_name,
                    status=STATUS_LEANUX,
                    source=label,
                    detail=None,
                )
        reports.append(report)
    return reports, probed
