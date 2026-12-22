# Ariadne Plugin for Antigravity

Installs the live **Ariadne** auxiliary sidecar pane, agent skill (`ariadne`), and repository rules into Google Antigravity.

## What's included

- **Live Auxiliary Pane (`sidecars/dock/`)** — Five-tab live viewer (**Changes**, **Tasks**, **Behavior**, **Decisions**, **Findings**) that tracks your active workspace folder and runs its own bundled `runtime/ariadne.py` against the workspace's `system/` data.
- **Agent Skill (`skills/ariadne/SKILL.md`)** — Full modeling, impact reconciliation, and verification workflow for coding agents.
- **Rules (`rules/AGENTS.md`)** — Keeps agents reconciling `system/` before reporting behavior changes done, without hand-editing `generated_at` or owner invariants.

## Prerequisites

- **Git** and **Python 3.11+** with `PyYAML` installed (`python3 -m pip install pyyaml`), or point `ARIADNE_PYTHON` to a virtualenv interpreter that has `PyYAML` installed (such as `ariadne-review/.venv/bin/python`).

## Install

Copy this directory into your Antigravity user plugins folder as `ariadne`:

### macOS / Linux

```sh
git clone https://github.com/simbolmina/ariadne-review.git
mkdir -p ~/.gemini/config/plugins
cp -R ariadne-review/plugins/antigravity ~/.gemini/config/plugins/ariadne
```

### Windows (PowerShell)

```powershell
git clone https://github.com/simbolmina/ariadne-review.git
New-Item -ItemType Directory -Force "$env:USERPROFILE\.gemini\config\plugins" | Out-Null
Copy-Item -Recurse -Force ariadne-review\plugins\antigravity "$env:USERPROFILE\.gemini\config\plugins\ariadne"
```

Then open **Customizations -> Plugins** in Antigravity (restart the app if the newly copied directory is not listed yet), enable **Ariadne**, and open the **Ariadne** side pane in any workspace containing a `system/` map.

## Trust boundary

The sidecar server executes only its own bundled `sidecars/dock/runtime/ariadne.py` against YAML data in your workspace's `system/` directory. It never executes scripts from the opened repository.
