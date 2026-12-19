# 👨‍💻 Developer Guide

This guide covers how to set up your environment, run tests, and release new versions.

## 🛠️ Environment Setup

We use **uv** for fast dependency management.

1. **Install uv** (if not installed):

   ```bash
   curl -LsSf https://astral.sh/uv/install.sh | sh
   ```

1. **Sync Dependencies**:

   ```bash
   uv sync
   source .venv/bin/activate
   ```

### 🐳 Local Testing (Docker)

Want to test your changes in a real Home Assistant instance?

```bash
docker compose -f docker/docker-compose.yml up -d
```

- **URL**: <http://localhost:8123>

- **Config**: `ha-config/` (mapped to `/config`)

- **Code**: `custom_components/` is mounted live. Restart HA to apply changes:

  ```bash
  docker compose -f docker/docker-compose.yml restart homeassistant
  ```

## 🧪 Testing & Linting

We use a comprehensive suite of tools to ensure code quality. The easiest way to run all checks is:

```bash
./scripts/check.sh          # fixes lint, formatting and Markdown in place, then checks
./scripts/check.sh --check  # read-only, exactly what CI runs
```

This script runs the following tools in order:

| Tool | Command | Description |
| :--- | :--- | :--- |
| **Deptry** | `uv run deptry .` | Checks for unused or missing dependencies. |
| **Ruff** | `uv run ruff check .` / `uv run ruff format .` | Lints and formats Python (including code blocks in Markdown). |
| **Codespell** | `uv run codespell` | Checks for spelling errors (configured in `pyproject.toml`). |
| **Mdformat** | `uv run mdformat <tracked .md files>` | Formats Markdown files. |
| **Yamllint** | `uv run yamllint --strict .` | Lints YAML files, including `.github/`. |
| **Actionlint** | `uv run actionlint` | Lints the GitHub workflows. |
| **Bandit** | `uv run bandit -c pyproject.toml -r custom_components/webasto_next_modbus` | Checks for security issues. |
| **Vulture** | `uv run vulture ...` | Finds dead/unused code. |
| **Mypy** | `uv run mypy custom_components/webasto_next_modbus` | Static type checking (strict). |
| **Pytest** | `uv run pytest --cov` | Runs the test suite; fails below the coverage threshold in `pyproject.toml`. |

If you want to run a specific check individually, you can use the `uv run <tool>` commands listed above.

The same tools are available as optional [pre-commit](https://pre-commit.com) hooks (`pre-commit install`); they run through `uv run`, so they use the locked versions.

### Dependencies and the lock file

`uv.lock` is committed and CI installs with `uv sync --locked`, so every run tests exactly the locked versions. After changing dependencies in `pyproject.toml`, run `uv lock` (or `uv sync`) and commit the updated `uv.lock` in the same change. Renovate updates both files together.

### Snapshot tests

`tests/test_snapshots.py` records every entity (registry entry and state), the device and the diagnostics download, each for both models in `tests/snapshots/`. When a change is intended, regenerate the snapshots and review the diff:

```bash
uv run pytest tests/test_snapshots.py --snapshot-update
```

### Real Home Assistant smoke test

`scripts/ha-smoke.sh` runs the integration in a real Home Assistant against the virtual wallbox and checks that it works:

```bash
./scripts/ha-smoke.sh                       # latest Home Assistant release
./scripts/ha-smoke.sh --ha beta             # newest beta (or release, if newer)
./scripts/ha-smoke.sh --ha 2026.11.0b3 --model unite --keep
```

It installs that Home Assistant into a throwaway venv, starts the virtual wallbox and a config entry for it, and waits for a few polls. It fails unless the polls succeed, the entities have values and the integration logs no errors or warnings. `--keep` leaves the configuration and the log behind for a look. The first run takes a few minutes because Home Assistant installs the requirements of its own core integrations.

Unlike the pytest suite it needs no `pytest-homeassistant` release for the target version, so it works on a Home Assistant beta the day it is published. The weekly *Upstream compatibility* workflow runs it against the latest release and the newest beta. HA betas appear about a week before each release, so a red beta run is the earliest warning.

## 📦 Release Playbook (Maintainers)

1. **Update Version**:

   - Bump `version` in `custom_components/webasto_next_modbus/manifest.json`.
   - Bump `version` in `pyproject.toml` (keep it in sync with the manifest) and run `uv lock`.
   - Move the `## [Unreleased]` section in `CHANGELOG.md` to the new `## [X.Y.Z] - YYYY-MM-DD - Short title` and start a fresh `## [Unreleased]` above it. The release notes are generated from this section, and the title becomes the release name (`vX.Y.Z - Short title`, shown by the Marketplace); a heading without a title stops the release. For a pre-release, give the `## [Unreleased] - Short title` heading the title instead.

1. **Verify**:

   Run the full check suite to ensure everything is correct:

   ```bash
   ./scripts/check.sh --check
   ```

1. **Tag & Release**:

   - Open the changes as a pull request from `chore/release-X.Y.Z` ("chore: release X.Y.Z"), squash merge it once the checks pass, and tag the merge commit on `main`.
   - Create the tag: `git tag -a vX.Y.Z -m "vX.Y.Z"` and push it: `git push origin vX.Y.Z`.
   - The **Release** workflow runs on the tag. It first checks that the tag matches the `manifest.json` and `pyproject.toml` versions and, for a final release, that `CHANGELOG.md` has a `## [X.Y.Z]` section, and stops otherwise. It then runs `./scripts/check.sh --check`, builds `webasto_next_modbus.zip` (for manual installs; the Marketplace and HACS install from the tagged source), extracts the matching `CHANGELOG.md` section and publishes the GitHub Release.
   - For a pre-release, use a tag with a suffix (e.g. `vX.Y.Z-beta.1`) and keep the plain `X.Y.Z` in `manifest.json` / `pyproject.toml`; the workflow marks it as a GitHub pre-release (the Marketplace offers it only with the repository's **Pre-release** switch on, HACS under "Show beta versions") and pulls notes from the `[Unreleased]` section.

1. **Branding**:

   - Icon and logo live in `custom_components/webasto_next_modbus/brand/` (`icon.png` 256×256, `icon@2x.png` 512×512, `logo.png`, `logo@2x.png`). The Marketplace shows them before install and they take precedence over [home-assistant/brands](https://github.com/home-assistant/brands); update both if the images change.
