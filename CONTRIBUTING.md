# Contributing

Thanks for taking a look at Playlink. This is a small, deliberately simple
project: a Python stdlib server, a vanilla PWA, and Docker packaging. Issues and
pull requests are welcome.

## Development

Requirements: Python 3.12+ (stdlib only) and Node only for `node --check`.

```bash
python3 -m py_compile app.py tests/*.py
node --check static/app.js
python3 tests/profile_mapping.py
python3 tests/integration.py      # uses tests/fake_engine.py on port 19199
```

`tests/integration.py` starts its own fake engine and a temporary SQLite DB; no
PS5, engine, or OIDC provider is needed. Run it before opening a pull request.

To run the app by hand without OIDC, see "Local check" in [docs/CONFIGURATION.md](docs/CONFIGURATION.md):

```bash
DEV_USER=alice PORT=8096 DB_PATH=/tmp/playlink-dev.db \
  PUBLIC_BASE=http://127.0.0.1:8096 python3 app.py
```

## Pull requests

- Keep changes focused and explain **why** in the description.
- Preserve the single-file, stdlib-only shape of `app.py` unless there is a
  strong reason to add a dependency or split it.
- Do not vendor third-party assets (the join page comes from the engine at
  runtime; icons and fonts are already local).
- Update the README when you add or change an environment variable or a
  user-visible behaviour.
- Tests are required for claim-state, auth, and engine-obfuscation changes.

## Security

Please do not open public issues for security problems — see `SECURITY.md`.

## Licence

By contributing you agree your contributions are licensed under the MIT
licence in `LICENSE`.
