# Leanux QuickCommand v0.2.0 — Phase 2 Report

## Current status

Repository integration note: this report records the earlier corrective pass
and its verification. The reviewed implementation and tests are now imported
into the official repository on a dedicated review branch, alongside these
reports and the specification in `docs/v0.2.0/`. The original README and the
local `LEANUX-COMMAND-REVIEW.txt` are preserved. Phase 3 remains unauthorized.
Statements below about no commits or an untouched checkout refer to the
historical corrective pass, not publication of this integration branch.

Integration verification in the official checkout: 85 hotkey tests passed;
available regression suite: 393 passed, 2 expected failures, with
`tests/test_command_view.py` explicitly excluded. The README SHA-256 stayed
`0a9ffed6fa3651e48c6f7e64e32ce869e512450ce9e0396b084efcaffde19c8e`.
Only the two Python additions and three documents are included. One
whitespace-only blank line in the specification was cleaned up.

API-contract correction implemented; independent review remains pending.
Phase 3 remains unauthorized. No commit, tag or push was made.
This report replaces earlier resolution claims based on injected backend
exceptions. Historical full-suite counts are not current verification.

## Corrected API contract

In GLib 2.72.0, SettingsSchemaSource.get_default()/lookup(), Settings.new(),
list_keys(), get_value(), get_string() and get_strv() expose no recoverable
GError output and have no throwing annotation. PyGObject's general mapping
of GError to GLib.Error does not imply these methods can raise it.

get_default()/lookup() return NULL for unavailable sources/schemas.
list_keys() reads schema metadata. get_value() reads the backend and falls
back to the schema default when no usable value is returned; string getters
use get_value(). These calls do not distinguish failed/unavailable stored
data from an ordinary default. Backend health cannot be certified here.

Sources: [settings](https://github.com/GNOME/glib/blob/2.72.0/gio/gsettings.c#L1213),
[schema sources](https://github.com/GNOME/glib/blob/2.72.0/gio/gsettingsschema.c#L375),
[backend reads](https://github.com/GNOME/glib/blob/2.72.0/gio/gsettingsbackend.c#L686).

## Implementation and tests

- Removed the lazy backend-exception resolver, cache, error report helper
  and hypothetical GLib.Error handlers. Programming errors propagate.
- Removed eight injected backend-failure tests and their exception doubles.
  They tested invented exception behavior, not a reachable GSettings error
  contract. This supersedes both the earlier exception-boundary resolution
  claim and the per-key backend-exception isolation claim.
- Preserved per-key candidate processing, invalid-path prevalidation,
  external/root-path scanning, canonical allocation, verdict type/status
  validation, and programming-error propagation regressions.
- Added a summary-wording regression and optional real-GI checks of throwing
  metadata and schema-default fallback using an isolated memory backend.
  The fallback check models an unset value; it does not pretend to inject
  or diagnose a backend failure. No dconf writes are performed.
- no-conflict-found now explicitly means no match among effective returned
  values. Its German detail discloses unobservable backend health/fallback.
- unknown remains for missing schemas, unavailable GI and unparseable
  returned bindings. No unsupported health probe was added.

## Documentation corrections

Invalid paths cause a GLib critical diagnostic and NULL return through
g_return_val_if_fail() under normal logging. They are not inherently fatal;
fatal-critical configurations can terminate. Missing schemas are separate:
construction uses fatal g_error(). Schema prechecks and path validation stay.

The specification distinguishes the superseded historical prefix rule from
current probing. Section 5.3 documents canonical, external and root source
labels: `/` renders as `custom-keybindings/`, with nonempty command appended.
The corrective footer existed in the reviewed upload; its unsupported error
contract has now been corrected, rather than claimed newly added.

## Verification

- Complete hotkey suite: **85 passed**, including both optional real-GI
  checks, with no deselections or skips in this environment.
- Separate GI-blocked hotkey run: **83 passed, 2 skipped**. Only the two
  explicitly optional real-GI checks skip; fake-based tests remain usable.
- Full available regression suite: **393 passed, 2 xfailed**; no skips.
  Command: `PYTHONDONTWRITEBYTECODE=1 python -B -m pytest -q -p no:cacheprovider
  --ignore=tests/test_command_view.py`. The GTK widget module is explicitly
  excluded; it was not validated by this run. The two xfails are existing
  same-UID filesystem-race limitations in bashrc tests.
- The regression run needed execution outside the sandbox: sandbox runs
  denied local HTTP sockets and altered filesystem trust-check behavior.
  Those failures were not reported as code regressions or silently skipped.
- Both changed Python files compile successfully in memory; Phase-3 symbol
  absence and removal of the backend exception machinery were checked.
- Lint not run: neither pyflakes nor ruff is installed. No lint-clean claim
  is made, and no new project dependency was added.
- Live GLib version here is 2.88. The 2.72 contract is supported by the
  upstream source review, not a claim that the tests ran on GLib 2.72.

## Change inventory

Only the five supplied files are updated: hotkey_gsettings.py,
test_hotkey_gsettings.py, leanux-v0.2.0-hotkey-spec.md, phase-1-report.md,
and phase-2-report.md. The repository checkout and LEANUX-COMMAND-REVIEW.txt
are untouched. Prepared and verified in a temporary package-layout copy.

## Remaining limitation

The previous requirement that every backend read failure become unknown is
not implementable with these getters. The corrected contract explicitly
limits the scan to observable values and uncertainty. This limitation must
remain visible in review and later CLI documentation. No Phase-3 behavior
is implemented and no Phase-2 approval is asserted by this report.
