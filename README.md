# Ariadne Alpha (Standalone Android Trial)

Ariadne links code rules in `system/` to the Android screens and `strings.xml`
wording that describe them, then generates a local, read-only HTML review page.

## Try the demo first (no installation)

Open `demo.html` directly in any browser. It works completely offline and uses
a fictional reading app.

## Install the CLI (outside your Android repository)

Requires Git and Python 3.11+:

```sh
python3 -m venv .venv
.venv/bin/pip install .
```

## Use it on your Android project

```sh
cd /path/to/your-android-app
/path/to/ariadne-alpha/.venv/bin/ariadne --repo . init
/path/to/ariadne-alpha/.venv/bin/ariadne --repo . snapshot
```

See `docs/guide.md` for the one-page walkthrough and `docs/agent-instructions.md`
for the short instruction to give your coding agent.
