# Leanux QuickCommand v0.2.0 — Phase 1 Report (Review Corrections Applied)

> Historical Phase-1 report. Counts and environment claims below describe that earlier run, not the current verification. The original prefix and minimum-length path rules are superseded: scanning accepts every syntactically valid listed path, including `/`; canonical `customN` matching applies only to allocation. See the current Phase-2 report for API-contract limits and current checks.

| | |
|---|---|
| **Phase** | 1 — Module skeleton (post-review correction pass) |
| **Scope** | Resolve the five independent Phase 1 review findings; re-verify all Phase 1 acceptance criteria (Specification Section 11) |
| **Repository state** | `HEAD` at tag `v0.1.0` (commit `997bb98`), detached; work remains **uncommitted** |
| **Specification** | `download/leanux-v0.2.0-hotkey-spec.md` (Revision 2 final + Phase-1-review corrections) |
| **Result** | **Phase 1 complete.** 39/39 Phase 1 tests green; full available regression suite green; all five findings resolved; no deviations from the approved architecture. |

---

## 1. Review findings and how each was resolved

### Finding 1 — Accelerator validation (modifier-only / zero keyval)

**Verified root cause against the GTK 4 sources** (`gtk/gtkaccelgroup.c`, GTK 4
`gtk-4-6` branch, fetched from gitlab.gnome.org). This is the key evidence the
review demanded ("make sure the GTK test double accurately represents the
relevant GTK behavior"):

* `gtk_accelerator_parse_with_keycode()` zeroes its out-params at entry, then
  consumes **known modifier tags even when no key follows**. For `<Super>` the
  loop sets `mods = GDK_SUPER_MASK`, the `while (len)` loop exits with
  `len == 0`, the `out:` block runs with `error == FALSE`, and the function
  returns **`(TRUE, keyval=0, mods=GDK_SUPER_MASK)`**. The empty string parses
  as `(TRUE, 0, 0)`. An unterminated tag (`"<Super"`) also yields
  `(TRUE, 0, 0)`. An unknown tag (`"<Unbekannt>a"`) is skipped and the
  remainder (starting with `">"`) then fails as a key name → `(FALSE, 0, 0)`.
* `gtk_accelerator_name()` renders modifiers in the fixed order of its
  `mask_text[]` table — **Shift, Control, Alt, Meta, Super, Hyper** — and
  renders an unresolvable keyval as the empty string, so `(0, SUPER_MASK)`
  renders as `"<Super>"`.

The old guard `if not success or (keyval == 0 and mods == 0)` therefore
**accepted** `<Super>` (success=True, keyval=0, mods≠0) and normalized it to
the modifier-only string `"<Super>"`.

**Fix (implementation):**

* New private helper `_parse_accelerator(value) -> tuple[int, int] | None`
  wraps `Gtk.accelerator_parse()` and applies the guard
  `if not success or keyval == 0: return None` — a zero keyval is rejected
  **regardless of the modifier mask**, exactly as the review requires.
* `normalize_accelerator()` is now `_gtk().accelerator_name(*_parse_accelerator(value))`
  with `None` on rejection. Comparison semantics unchanged: `(keyval, mods)`
  pair, never the string.

**Fix (test double):** `FakeGtk` was rewritten to mirror the verified C
semantics, including all the cases above:

* `accelerator_parse("<Super>")` → `(True, 0, SUPER_MASK)` (was
  `(False, 0, 0)` — the inaccuracy the review flagged);
* `accelerator_parse("")` → `(True, 0, 0)`; `accelerator_parse("<Super")` →
  `(True, 0, 0)`; `accelerator_parse("<Unbekannt>a")` → `(False, 0, 0)`;
  keycode forms (`"0x2f"`) → `(False, 0, 0)` (no keycode storage requested —
  `accelerator_parse` always passes `codes == NULL`);
* modifier tag table extended to GTK's exact set and order (case-insensitive):
  `<Primary>`, `<Control>`, `<Shift>`, `<Shft>`, `<Ctrl>`, `<Ctl>`, `<Alt>`,
  `<Meta>`, `<Hyper>`, `<Super>`;
* `accelerator_name()` now returns `""` for an unresolvable keyval (was
  `"<prefix>0x0"`) and lowercases single-character keyvals like
  `gdk_keyval_to_lower()`;
* real GDK keyval numbers for all covered names (`space=0x20`, `a/A`,
  `k`, `s`, `F3`, `F4`, `XF86Keyboard=0x1008FFB3`).

**Regression coverage added** (`tests/test_hotkey_gsettings.py`):

* `TestGs03NormalizeRejectsUnparseable.test_modifier_only_accelerators_are_rejected`
  — `<Super>`, `<Control>`, `<Super><Alt>`, `<Super` all → `None`;
* `TestGs03NormalizeRejectsUnparseable.test_zero_keyval_rejected_regardless_of_mask_and_success`
  — adversarial `_ZeroKeyvalGtk` double pins the guard contract for
  `(True, 0, SUPER_MASK)`, `(True, 0, 0)`, `(False, 0, SHIFT_MASK)` and
  `(False, 0, SUPER|HYPER)`;
* `TestGs02NormalizeAccelerator.test_matches_real_gtk_vectors` — pins the
  double to the verified C behavior vectors (case-insensitive tags, `<Shft>`,
  `<Primary>`→Control, unknown-tag skip, keycode rejection,
  `accelerator_name(0, SUPER_MASK) == "<Super>"`).

### Finding 2 — GSettings path validation

**Fix (implementation):**

* `_is_valid_dconf_path()` now mirrors the `g_settings_new_with_path()`
  preconditions: absolute, at least `"/x/"`, no consecutive slashes
  (`"//" not in path`), plus an `isinstance` guard. Deliberately stricter
  than strictly necessary — a malformed list entry must never reach Gio.
* New `_is_plausible_binding_path()` = dconf validity **and** the exact
  `BINDING_BASE_PATH` prefix — entries with unrelated prefixes (e.g.
  `/org/gnome/other/tool/custom2/`) are malformed for this list and are
  skipped.
* `find_leanux_binding()` (the only Phase-1 probe site, and the same site the
  Phase-2 scanner reuses) validates **before** `_binding_settings(path)`
  calls `Gio.Settings.new_with_path()`. `get_status()` inherits the same
  guarantee through `find_leanux_binding()`.

**Regression coverage added:** `TestBindingPathValidation` — dconf validity
rules (consecutive slashes, missing slashes, `"/"`, empty, non-string),
gsd-prefix requirement, and two end-to-end tests proving that malformed
entries (`custom0//`, unrelated prefix, `custom4` without trailing slash,
bare `custom5`, empty entry) are skipped **before** Gio: the recorded
`requested_paths` contain only the valid path.

### Finding 3 — Slot allocation (exact matching)

**Fix (implementation):**

* Replaced the permissive `re.search(r"custom(\d+)/?$", entry)` with
  `_binding_slot(entry)`: exact matching only. A slot is occupied by either a
  bare canonical `customN` identifier or the **corresponding full GNOME
  binding path** (`BINDING_BASE_PATH + "customN/"`); the suffix pattern is
  `custom(0|[1-9][0-9]*)\Z` (canonical decimal, no leading zeros).
* `next_free_binding_path()` collects slots via `_binding_slot()`.
* Non-matching entries — `mycustom3`, `custom03`, `custom-3`, bare
  `custom3/`, full paths **without** trailing slash, unrelated paths that
  merely end in `customN` (e.g. `/foo/bar/custom3/`), non-strings — do not
  occupy a slot and are never modified.

**Regression coverage added:** `TestGs05LowestFreeSlot.test_exact_matching_only`,
`.test_unrelated_paths_ending_in_customN_do_not_occupy_slots` (the review's
required regression — including the gsd-sibling lookalike
`/org/gnome/settings-daemon/plugins/media-keys/other/custom7/`),
`.test_full_path_without_trailing_slash_is_not_a_slot`,
`.test_leading_zero_slot_is_ignored`.

### Finding 4 — Specification consistency (Section 5.1)

* Spec Section 5.1 now documents the **verified canonical modifier order
  Shift, Control, Alt, Meta, Super, Hyper** (`gtkaccelgroup.c mask_text[]`)
  — the previous text had Hyper and Super swapped — plus the newly verified
  modifier-only parse semantics and the resulting zero-keyval rejection rule.
* Spec Section 3.1 (`normalize_accelerator()` contract bullet) updated with
  the same rule; Spec Section 10.3 GS-03 updated with the modifier-only
  vectors. Implementation, tests and specification now state the identical
  contract; `TestGs02NormalizeAccelerator.test_canonical_modifier_order_is_shift_control_alt_meta_super_hyper`
  pins the order in code.
* Revision history appended to the spec footer (Phase-1 review corrections).

### Finding 5 — Source documentation language

* All module docstrings, function docstrings, inline comments and test-file
  comments in `src/leanux/hotkey_gsettings.py` and
  `tests/test_hotkey_gsettings.py` are now **English** (checked with a
  scripted German-word scan: 0 hits in comments/docstrings).
* **German user-facing diagnostics are preserved unchanged**, exactly as the
  review requires — these are the strings that surface through the CLI:
  `"GI nicht verfügbar: …"` (both lazy accessors) and
  `"GSettings-Schema nicht gefunden: …"` (schema check). Verified
  programmatically after the rewrite.
* Spec O-6 is now **[CLOSED — Phase 1 review]**, recording the decision:
  German CLI messages/diagnostics, English source comments/docstrings. The
  spec's Section 3.1 module-docstring sketch was translated to match the
  shipped module.

---

## 2. Changed files

| File | Change |
|---|---|
| `src/leanux/hotkey_gsettings.py` | rewritten within the approved Phase-1 scope: English documentation, `_parse_accelerator()` guard, strengthened `_is_valid_dconf_path()`, new `_is_plausible_binding_path()`, exact-match `_binding_slot()`, `_lookup_schema()` helper (shared by `schema_available()` and the Phase-2 scanner seam) |
| `tests/test_hotkey_gsettings.py` | rewritten: accurate `FakeGtk`, adversarial `_ZeroKeyvalGtk`, English documentation, new regression tests for findings 1–3 (test count 24 → 39) |
| `download/leanux-v0.2.0-hotkey-spec.md` | Sections 3.1, 5.1, 10.3 (GS-03), 12 (O-6), revision footer — consistency edits only; no architecture decision changed |
| `download/leanux-v0.2.0-phase1/` | refreshed snapshot of the corrected module + tests |

No other repository file was touched. v0.1.0 behavior and its regression suite
are untouched (verified below). `LEANUX-COMMAND-REVIEW.txt` does not exist in
this working copy and was neither created, read, nor referenced.

## 3. Implementation decisions (within reviewer-granted discretion)

1. **Guard lives in `_parse_accelerator()`, not in `normalize_accelerator()`.**
   The Phase-2 scanner compares stored candidates on the same `(keyval, mods)`
   pairs; centralizing the zero-keyval rejection guarantees the scanner can
   never treat a modifier-only value as a matchable binding.
2. **Two-tier path validation.** `_is_valid_dconf_path()` is the Gio-safety
   floor; `_is_plausible_binding_path()` adds the gsd prefix for probing. Slot
   *allocation* additionally demands the canonical `customN` suffix (finding
   3), while *probing* still accepts any path under the gsd prefix — this
   keeps hand-written Leanux bindings (which gsd would honor) recognizable and
   removable without weakening the allocation contract.
3. **Canonical decimal only for slots** (`custom03` is ignored): GNOME
   Settings writes canonical decimal; a non-canonical entry cannot collide
   with an allocated path anyway, so ignoring it is safe and keeps the
   allocator deterministic.
4. **Test double uses real GDK keyval numbers** where covered (`space`, ASCII
   letters, `F3`/`F4`, `XF86Keyboard=0x1008FFB3`). `XF86Keyboard` was verified
   to be a real keysym (`XF86XK_Keyboard`, added to X11 `XF86keysym.h` in
   2017, value `0x1008FFB3`), so the stock `switch-input-source` default
   `['<Super>space', 'XF86Keyboard']` parses fully in real GTK — important
   for the Phase-2 scan vectors (CF-01/CF-09 must not depend on a phantom
   unknown).
5. **`_lookup_schema(gio, schema_id)` extracted** from `schema_available()`
   so the Phase-2 scanner can distinguish "Gio entirely unavailable" from
   "one curated schema missing" (CF-05 vs CF-08 semantics) without duplicating
   the lookup logic.

## 4. Test results

Environment: CPython 3.12.16, pytest, **no PyGObject/GTK available** in this
sandbox (`import gi` fails; system GI libraries cannot be installed without
root). Consequences, applied consistently with the spec's own two-tier test
strategy (Section 10.1):

* The Phase-1 suite (`tests/test_hotkey_gsettings.py`) is GI-free by design —
  all 39 tests run and pass.
* The full **available** regression suite runs as
  `pytest -q --ignore=tests/test_command_view.py`; that one module needs GTK
  at collection time (`import gi` on line 1) and cannot run in this sandbox.
  This is a pre-existing environment constraint, not a change from the
  previous phase run.

| Suite | Result |
|---|---|
| `pytest -q tests/test_hotkey_gsettings.py` | **39 passed** |
| `pytest -q --ignore=tests/test_command_view.py` (full available regression suite) | **344 passed, 3 skipped, 2 xfailed** |
| skips | 3 × `test_bashrc_recovery.py` "ACL tools unavailable" — pre-existing environment skips, unrelated to this work |
| xfails | 2 × `test_bashrc.py` atomic-replace xfail markers — pre-existing |

## 5. Phase 1 acceptance criteria (Specification Section 11) — verification

| Acceptance criterion | Status |
|---|---|
| GS-01…05 green | ✅ GS-01 (5 tests), GS-02 (4), GS-03 (3), GS-04 (2), GS-05 (5) — plus `TestBindingPathValidation` (4) for the finding-2 regressions |
| GS-12 green | ✅ (5 tests) |
| CF-02, CF-04 (reader-level) green | ✅ (8 tests) |
| Module imports on a `gi`-less interpreter — no GI import at module load | ✅ in-process (`sys.modules['gi'] = None`) and subprocess variant; `_GIO_MODULE`/`_GTK_MODULE` stay `None` |
| v0.1.0 regression guarantees preserved | ✅ full available suite green; no existing file modified |

## 6. Deviations

**None from the approved architecture or behavioral contracts.** Notes for the
record:

1. `DEFAULT_ACCELERATOR` remains `<Super><Alt>space` (final approval).
2. The spec's GS-03 row was *strengthened* (modifier-only vectors added) —
   no criterion was weakened.
3. The pre-existing GS-04 test asserted a single `new_with_path` request; the
   analogous new get_status test asserts two requests (find + status re-read)
   because `get_status()` legitimately re-reads the found path — asserted
   explicitly rather than weakened.
4. GTK behavior claims in this report are verified from the GTK 4
   `gtk-4-6` branch sources (`gtkaccelgroup.c`) and X11 keysym data, because
   this sandbox cannot run GTK (no system GI). The verification method and
   sources are cited inline; the test double is pinned to those verified
   vectors so a real-GI environment (repo CI per Section 10.1) will exercise
   the same semantics.

## 7. Final self-review

* Re-read both shipped files end-to-end after the last edit; no placeholder,
  no leftover German comments, no `TODO`/`XXX`.
* Re-verified the guard with an adversarial double (not only with the
  well-behaved `FakeGtk`).
* Re-verified that malformed-path skipping happens strictly before
  `new_with_path()` by asserting on the recorded `requested_paths` — the
  strongest observable evidence available without GLib.
* Confirmed the German diagnostics survived the rewrite (asserted in-process).
* Confirmed `git status`: only the two Phase-1 files are untracked additions;
  nothing else in the repository changed; nothing committed, tagged, or
  pushed.

## 8. Addendum — Phase-2 review supersession (recorded here for traceability)

The Phase-2 independent review (see `download/phase-2-report.md`, §9, finding
2) **superseded one element of this report's Finding 2 fix**, and the
corrective review (see `download/phase-2-report.md`, §11, finding 2)
superseded a second element of the same fix: the
`_is_plausible_binding_path()` requirement of the exact `BINDING_BASE_PATH`
prefix. The reviewer verified against the GNOME Settings Daemon sources that
`init_kbd()` reads every entry from `custom-keybindings` and passes each path
directly to `media_key_new_for_path()`, which calls
`g_settings_new_with_path(CUSTOM_BINDING_SCHEMA, path)` with the supplied
path — the daemon does **not** enforce the canonical prefix, so a valid
external path (e.g. `/org/foo/leanux/`) carries a live binding that the
Phase-1 rule would have silently missed.

Current contract (implemented in the Phase-2 corrective pass, Specification
Section 4.2 **[CORRECTED — Phase 2 review]**):

* **Probing** (scanning + Leanux-binding recognition): general dconf validity
  only — absolute, trailing `/`, no `//` — still validated in Python before
  any `Gio.Settings.new_with_path()` call (the core of the Phase-1 finding 2
  fix stands; only the prefix clause is dropped).
* **Slot allocation**: exact canonical `customN` matching, unchanged
  (Phase-1 finding 3 fully intact).
* **[Superseded again — corrective review]** the "at least `/x/`" minimum
  length quoted above (Finding 2 fix, `TestBindingPathValidation`'s former
  `len(path) >= 2` assertion) was wrong: GLib's `path_is_valid()` (verified,
  glib 2.72.0) imposes no minimum length and accepts the root path `/`.
  Scanning and recognition now accept it like any other valid listed path;
  every genuinely invalid entry is still rejected before Gio. See Phase-2
  report §11, finding 2.

Three Phase-1-era tests were revised to this corrected contract during the
corrective pass (documented in the Phase-2 report §9); the revision was
reviewer-directed and retains every invalid-entry skip-before-Gio assertion.
All other Phase-1 findings (1, 3, 4, 5) are unaffected and remain in force.

## API-contract clarification

`g_settings_new_with_path()` rejects invalid paths via `g_return_val_if_fail()`: a critical diagnostic and NULL return under normal logging, not an inherent abort. Missing schemas during construction use fatal `g_error()`. Fatal-critical configurations can also abort on invalid paths. The current scanner reads effective GSettings values; silent default fallback is not distinguishable from ordinary defaults. No backend-health guarantee is made.
