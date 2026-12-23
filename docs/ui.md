# Desktop client (Flutter)

**The Flutter desktop app (`clients/flutter_desktop`) is the only UI client.**
Python no longer ships a Tkinter shell: `src/scribeforge/ui/tk_window.py`,
`runtime_window.py` and `app.run_ui` were removed, and `scribeforge ui` no
longer exists. The CLI (`scribeforge.cli:main`) is the local backend and the
automation entry point; it never opens a desktop window. Python still keeps
`scribeforge.ui.viewmodel` for tested, framework-free review decisions.

Screens, tokens and onboarding rules are specified in
[`design-pattern.md`](../design-pattern.md). All screens and widgets under
`clients/flutter_desktop/lib/` converge on `ScribeTheme` tokens
(`ScribePalette`, `ScribeType`, `ScribeSpacing`, `ScribeRadii`,
`ScribeBreakpoints`), enforced by `test/design_token_compliance_test.dart`.
Bilingual localization (`zh`/`en`) lives in domain-layered catalogs under
`lib/l10n/` (`desktop_strings.dart` + `strings_*.dart`), and dialogs use
`ResponsiveDialogBody` to stay overflow-free down to `800×600` at `1.5×` text
scale (guarded by `test/l10n_coverage_test.dart` and
`test/responsive_narrow_window_test.dart`). This page covers how the desktop
app talks to the backend.

## Entry points and first-run

Opening the app is the whole onboarding story:

| Surface | Purpose |
| --- | --- |
| Library banner (`_firstRunOnboarding`) | Exactly one primary action: connect the core, configure the runtime, or import the first book. |
| Setup wizard (`runtime_setup_dialog.dart`) | Four-step journey: machine check, engine environments, models (with local reuse), sample self-check. |
| Settings → 本地模型 | Model location, on-disk presence, `runtime-discover-models`, switching to an existing model directory. |
| Help (`workspace_help_dialog.dart`) | The same four steps, review shortcuts and evidence rules. |

The wizard drives `scribeforge setup --json --cancelable` and streams its
schema-v1 progress records. Model reuse is decided by two read-only commands:
`runtime-status --json` (`models` block) and `runtime-discover-models --json`.
A backend can be repaired by name (`setup --backend <name>`), and the final
result record names the failed step, which the dialog links to its own repair
button.

## Image previews

`scribeforge.adapters.image_preview` is the viewer's image I/O boundary:
`load_preview(path, box=..., upscale=...)` opens a file, applies the EXIF
orientation, converts to RGB for display, and fits it into a box. Page images are
only ever shrunk; crops may be enlarged so small regions stay readable. Missing
files raise `FileNotFoundError` and undecodable bytes raise `ValueError`, and the
shell reports either in the caption.

Previews are display-only. They are never written back, never cached into the
store, and never feed the OCR, verification, decision, or export layers, so the
source evidence stays untouched.

## Layering

- `scribeforge.ui.viewmodel` holds labels, evidence rows, image paths, and the
  tested `resolve_review_row` application action. It imports no GUI framework
  and is unit tested against a real `SQLiteStore`, so the decision contract is
  verified without a display.
- The Flutter client talks only through versioned JSON CLI commands and the
  file picker; it renders evidence read-only and never rewrites stored OCR,
  alignment, VLM readings or accepted decisions.
- Image previews still go through `scribeforge.adapters.image_preview` for
  Python-side tooling; the Flutter client uses `pdfrx` and its own display-only
  image widgets with the same rule: previews are never written back.

## Evidence rules

The shell reads only what the CLI reads: `SQLiteStore`, `review_queue`, and
`review_detail`. It never rewrites source OCR, never invents text, and never
hides an unresolved pair — a project with queued pairs shows them in the queue
and in the library row count.

## Backend exit codes the client must respect

`process` returns `0` (all pages), `1` (some pages failed, retryable),
`2` (fatal setup/input problem) and `130` (user cancellation). `setup` returns
`0`, `2` (fatal), `130` (cancelled). The client treats a non-zero exit as
failure even when a result record claims success, and never infers a report
from human-readable output.
