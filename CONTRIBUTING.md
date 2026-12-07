# Contributing to WeaverAI Platform

Thanks for your interest in improving WeaverAI Platform! This guide explains how to set up a development
environment, what we expect from a pull request, and how we review contributions.

By participating you agree to follow our [Code of Conduct](CODE_OF_CONDUCT.md).

## Ways to contribute

- **Report a bug**: open an issue using the *Bug report* template. Include versions, steps to reproduce, and logs.
- **Suggest a feature**: open an issue using the *Feature request* template, or start a thread in Discussions.
- **Improve the docs**: fixes to `docs/`, READMEs and the installation manual are very welcome.
- **Add or update a catalog app**: see [`docs/catalog/`](docs/catalog/) for how an app is laid out
  (`pipeline.yaml`, values, chart).
- **Fix a bug or build a feature**: for anything bigger than a small fix, please open an issue first so we can
  agree on the approach before you invest time.

Security vulnerabilities must **not** be reported in public issues. See [SECURITY.md](SECURITY.md).

## Development setup

Requirements: Python 3.11, Node.js 18 or newer, and (optionally) a Kubernetes cluster such as kind or k3s for
end-to-end testing.

### Backend (`backend/`)

```bash
cd backend
python3.11 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt   # also installs ../mcp in editable mode
uvicorn app.main:app --host 0.0.0.0 --port 9000 --reload
```

Checks to run before every pull request:

```bash
mypy app
pytest -q
```

See [`backend/README.md`](backend/README.md) for the code layout and conventions.

### Frontend (`frontend/`)

```bash
cd frontend
npm ci
npm run dev        # dev server; proxies /api to the backend
```

Checks to run before every pull request:

```bash
npm run typecheck
npm run lint
npm test
npm run build
```

### MCP server (`mcp/`)

```bash
cd mcp
uv sync            # or: pip install -e .
uv run python -c "import waip_mcp, waip_mcp.server"
```

### Installer and catalog (`Installation/`)

Shell scripts must pass `bash -n` and ideally `shellcheck`. YAML must parse. Never commit real credentials. Use
pipeline variables marked `sensitive: true` with a `CHANGE_ME_…` default instead (see any app under
`Installation/apps/`).

## Pull request guidelines

1. Fork the repo and create a branch from `main` (`fix/…`, `feat/…`, `docs/…`).
2. Keep each pull request focused on one change. Add or update tests for behaviour changes.
3. Update the docs (`docs/`, READMEs) when you change behaviour, configuration, or a feature flag.
4. Make sure all the checks above pass locally.
5. Write clear commit messages. The [Conventional Commits](https://www.conventionalcommits.org/) style is
   appreciated.
6. **Sign off your commits** (Developer Certificate of Origin):

   ```bash
   git commit -s -m "fix(backend): handle empty kubeconfig"
   ```

   The sign-off certifies that you wrote the change or otherwise have the right to submit it under the project's
   license. See <https://developercertificate.org/>.

7. Fill in the pull request template. A maintainer will review it. Please be patient and responsive to feedback.

## Feature flags

Optional subsystems are gated by backend environment variables (for example `BACKUP_FLAG`, `SKILLS_FLAG`,
`ASSISTANT_FLAG`). New optional features should follow the same pattern. See
[`docs/architecture/feature-flags.md`](docs/architecture/feature-flags.md).

## License

By contributing, you agree that your contributions will be licensed under the [Apache License 2.0](LICENSE).
