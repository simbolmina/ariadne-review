# Ariadne Behavior Model

When working in a repository that contains a `system/` Ariadne model:

- Follow the `ariadne` skill whenever mapping a subsystem or refreshing `system/` after a behavior change.
- Reconcile `system/` before reporting a behavior change done: create a task report (`ariadne report new ...`), run `impact --scope task`, update invalidated claims/anchors (`anchor --remap --all` first), answer every required item via `disposition`, and run `verify` and `lint --report <id>`.
- Never hand-edit `generated_at`, `source: owner` invariants, relationship `via` sentences, or domain summaries; report conflicts instead.
- Never delete a node or surface when a feature is removed; retire it with `status: retired` and `retired_by: R-NNN`.
