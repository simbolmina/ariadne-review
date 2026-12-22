# Ariadne Plugin for DeepSeek Harness (DSH)

Adds a live **Ariadne** right-sidebar tab to DeepSeek Harness (next to Files and Terminal). It follows the active session's workspace directory, so one install works across every repository that owns a `system/` model.

## What's included

- **Prebuilt host & client bundles** (`lib/index.js`, `lib/client.js`) — ready to install without rebuilding.
- **Bundled trusted runtime** (`runtime/ariadne.py`) — the host always runs this copy against the workspace's `system/` YAML data and never executes repository-supplied code.
- **Bundle patch & metadata** (`cordis.patch.yml`, `package.json`, `locale/`, `icon.svg`) plus TypeScript/TSX source (`src/`).

## Prerequisites

- **Git** and **Python 3.11+** with `PyYAML` installed (`python3 -m pip install pyyaml`), or set `ARIADNE_PYTHON` (or `config.python`) to a virtualenv Python that has `PyYAML`.

## Install

Clone `ariadne-review` and install this directory through DSH's `plugin_manager` (do not hand-edit your profile's `package.json` or `cordis.patch.yml`):

```sh
git clone https://github.com/simbolmina/ariadne-review.git
```

Then install the bundle via DSH `plugin_manager`:

```text
plugin_manager install_bundle  target: /path/to/ariadne-review/plugins/dsh
```

Open the tab from the right sidebar or with `Ctrl+Alt+A` (`Cmd+Alt+A` on macOS) inside any session whose workspace contains a `system/` Ariadne model.

## Rebuilding from source (optional)

If you modify files under `src/`, rebuild with a local DeepSeek Harness checkout (`DSH_CHECKOUT=/path/to/deepseek-harness`):

```sh
DSH_CHECKOUT=/path/to/deepseek-harness "$DSH_CHECKOUT/node_modules/.bin/tsdown" --config /path/to/ariadne-review/plugins/dsh/tsdown.config.ts
```

## Trust boundary

- Every `/ariadne/*` route applies DSH's `connection.requestRejection` (Host/Origin/auth fence) and fails closed (`503`) if Connection is absent.
- The host executes only its bundled `runtime/ariadne.py` against workspace data (`system/`).
- `POST /ariadne/disposition.json` is the only write endpoint; the runtime recomputes impact before recording dispositions and rejects unknown items.
