# Agent guide

Home Assistant custom integration (domain `webasto_next_modbus`) for the Webasto Next and the Ampure / Webasto Unite wallbox. Modbus TCP for live data and control, an optional REST API (the wallbox web interface) for extras. Config flow only, local polling, quality scale Platinum, distributed through the Home Assistant Marketplace (HACS before HA 2026.11).

This file holds the rules and pitfalls that the code does not show. For everything else, read the code and `docs/` (`architecture.md`, `development.md`, `rest-api.md`; user docs in `reference.md`, `automations.md`, `support.md`).

## Commands

```bash
uv sync                      # install the locked dependencies
./scripts/check.sh           # fixes lint/format/Markdown in place, then runs every check
./scripts/check.sh --check   # read-only; exactly what CI runs
uv run pytest tests/test_snapshots.py --snapshot-update   # after intended entity/diagnostics changes; review the diff
./scripts/ha-smoke.sh [--ha latest|beta|VERSION] [--model next|unite]   # real HA + simulator, no test package needed
```

`check.sh` runs deptry, ruff, codespell, mdformat, yamllint, actionlint, bandit, vulture, mypy (strict) and pytest with a coverage floor. Run it before every commit. It must work with macOS bash 3.2 (no `mapfile`, no associative arrays).

## Layout

- `custom_components/webasto_next_modbus/`
  - `const.py`: every register (`RegisterDefinition`), the Next and Unite register sets, enum maps.
  - `hub.py`: `ModbusBridge`: read plan, decoding, retries, writes, the Life Bit keep-alive loop.
  - `coordinator.py`: Modbus polling, device triggers, the connection repair issue.
  - `rest_client.py` / `rest_coordinator.py`: REST API client (JWT) and its own 60 s coordinator.
  - `__init__.py`: setup/unload, actions (registered in `async_setup`).
  - Platforms: `sensor`, `binary_sensor`, `number`, `switch`, `select`, `text`, `button`; plus `device_trigger`, `diagnostics`, `config_flow`.
  - `brand/`: icon and logo for the Marketplace. `quality_scale.yaml`: keep it truthful.
- `virtual_wallbox/`: simulator (in-process unit for tests, TCP server on tmodbus for development).
- `blueprints/automation/webasto_next_modbus/`: shipped blueprints (`homeassistant: min_version` must match `hacs.json`).
- `scripts/`: `check.sh`, `ha-smoke.sh`, `watch-repo.sh` (maintainer: new GitHub activity).

## Next vs. Unite

The model (`MODEL_NEXT` / `MODEL_UNITE`, chosen in the config flow) changes the register layout: the Unite has telemetry on input registers, some rescaled or wider registers, a three-phase switch (register 405, firmware-dependent) and no session command (5006). Always get registers through `get_sensor_registers(model)` and its siblings in `const.py`, never from `SENSOR_REGISTERS` directly. The REST API differs too (`rest_client._is_unite`): LED brightness (Next) vs. LED dimming level and randomised delay (Unite). Any new feature must state which model it applies to, and tests should cover both (`make_config_entry(model=...)` in `tests/conftest.py`; the snapshot tests run for both models).

Discovery: the Next by hostname, the Unite by Vestel MAC prefixes plus its brand over Modbus. No MAC address or hostname of a real Unite is known; when a user reports one, check `VESTEL_MAC_PREFIXES` in `config_flow.py` and the `dhcp` matchers in `manifest.json` (a test keeps them in step).

## Adding an entity

1. Modbus: add a `RegisterDefinition` to the right tuple in `const.py` (`SENSOR_REGISTERS`, `NUMBER_REGISTERS`, `BUTTON_REGISTERS`, `CONTROL_REGISTERS`) and check the Unite overrides/skips below it. REST: add the field to `rest_client.py` and an entity subclassing `WebastoRestEntity`.
1. Add the name (and states) to `translations/en.json` and `de.json`, an icon to `icons.json`, and exception messages under `exceptions` for anything that can fail.
1. Niche diagnostics get `entity_category="diagnostic"` and start disabled (`entity_registry_enabled_default=False`).
1. Regenerate the snapshots, update `docs/reference.md`, add a CHANGELOG entry.

## Rules

### Home Assistant patterns

- Runtime objects live on `entry.runtime_data` (`WebastoConfigEntry = ConfigEntry[RuntimeData]`), never in `hass.data`, except state that must outlive a failed setup (the connection memory in `coordinator.py`, see the comment there).
- Entities inherit from `CoordinatorEntity` via `entity.py`; unique IDs are `<prefix>-<key>` and `<prefix>-rest-<key>` and must never change.
- `OptionsFlow` subclasses must not store `config_entry` themselves.
- User-facing errors are translated (`translation_domain`/`translation_key`): `ServiceValidationError` for bad input, `HomeAssistantError` for failed writes, `ConfigEntryAuthFailed` for rejected REST credentials.
- Fully async and fully typed (`from __future__ import annotations`, mypy strict, avoid `Any`).

### Modbus connection

- The connection belongs to Home Assistant's `modbus` integration (`"dependencies": ["modbus"]`). Get units with `async_get_unit(hass, entry, ModbusTcpParams(...), unit_id)` in setup and `async_get_temporary_unit(...)` in config flows. Never open a Modbus client of our own (the wallbox has one Modbus TCP slot) and never close the shared connection.
- Minimum Home Assistant is **2026.9.0** (first release with `async_get_unit`). `ModbusUnit.require_timeout` exists only from modbus-connection 4.11; the bridge calls it when available.

### Dependencies

- `manifest.json` `requirements` stays **empty**: `aiohttp` and `modbus-connection` come with Home Assistant core, and a `>=` requirement there can break pip resolving HA's own pins ([#88](https://github.com/tomwellnitz/Webasto-Next-Modbus/issues/88)). They still go in `pyproject.toml` `[project].dependencies` because the code imports them.
- The integration does not use `pymodbus`. The dev group pins `modbus-connection[tmodbus]`, `tmodbus` and `pymodbus` to exactly what HA's `modbus` manifest requires in the HA version that `pytest-homeassistant` pins (`pymodbus` only because HA's `modbus` integration imports it). `tests/test_dependency_pins.py` fails when they drift apart. Renovate never bumps these three (HA usually pins older releases than PyPI's newest); when a Home Assistant update changes them, its PR fails that test, and you set the pins by hand on that PR (`uv lock` afterwards).
- Tests use `pytest-homeassistant`, never `pytest-homeassistant-custom-component` (discontinued); never install both.
- After any dependency change, run `uv lock` and commit `pyproject.toml` and `uv.lock` together (CI installs with `uv sync --locked`).
- `.github/workflows/upstream-compat.yml` runs weekly against the latest Home Assistant and its `modbus` requirements; a red run is an early warning for the next HA release.

### Renovate and auto-merge

- Renovate (`.github/renovate.json5`) handles `pep621`, `github-actions` and `pre-commit`: weekly, a 7-day minimum release age (2 days for patches), grouped PRs. `rangeStrategy: update-lockfile` keeps ranges as they are; never let Renovate tighten them (#88).
- `pytest-homeassistant` and `homeassistant` share the group `home assistant test env`. The three Modbus pins are disabled in Renovate (see Dependencies).
- Patch, minor and digest updates are auto-merged once the required checks pass; majors (including January's HA release) wait for review. Dependabot alerts stay on; Renovate opens security PRs regardless of schedule.
- Branch protection on `main` requires the checks `build (3.14.2)`, `validate` and `Analyze (python)`. Renaming a job or changing the CI Python version renames the check: update the rule in the same change. Do not require approvals (the bot cannot approve, which deadlocks auto-merge) and keep "Require branches to be up to date" off (`strict: false`).

### Commits, PRs and GitHub posts

- **No AI attribution anywhere on GitHub** (commits, PRs, issues, comments, reviews): no `Co-Authored-By` trailers, no session links, no "Generated with" footers. `.claude/settings.json` enforces this for Claude Code.
- Branch names: `<type>/<short-kebab-description>`, type one of `feat`, `fix`, `chore`, `docs`, `refactor`, `test`, `ci`. In cloud sessions, create such a branch before the first push.
- User-visible changes get a CHANGELOG entry under `[Unreleased]`. Release steps are in `docs/development.md`.

### Maintainer workflows

Use these without being asked; the maintainer does not keep track of them.

- **New issue or PR, or a new push to one:** assess it with the `triage` skill (it runs `/code-review` at the right level). Draft replies; post only when the maintainer says so.
- **The maintainer approves a merge:** follow the `merge-pr` skill (credit, fork push, run approvals, squash merge, thanks).
- **Release:** follow the Release Playbook in `docs/development.md`. Bundle merged PRs into one release instead of releasing each one, and keep any hold you promised a contributor.
- **Before a release, or when Home Assistant changes the quality scale rules:** re-assess the integration with the `quality-scale` skill.
- **While a session works on contributor PRs:** run `./scripts/watch-repo.sh` with the Monitor tool (30 minutes, re-arm on expiry) and check each event right away. Stop re-arming after an hour without events or without an answer from the maintainer, and say so.
- **After editing `AGENTS.md` or a skill, or when a new Claude model ships:** run `/claude-api prompt-audit`.

## Testing

- Integration tests run in a real Home Assistant: opt in with `pytestmark = pytest.mark.usefixtures("fake_modbus")`, use the `wallbox` / `config_entry` fixtures from `tests/conftest.py`, mock REST with `aioclient_mock`.
- `fake_modbus` replaces `async_get_unit` / `async_get_temporary_unit` with in-process `VirtualWallboxUnit`s. Bridge unit tests use `modbus_connection.mock.MockModbusConnection` or a scripted unit. `tests/test_shared_connection.py` runs a real entry against the TCP simulator. No global module stubs.
- `tests/test_snapshots.py` records every entity, the device and the diagnostics; review snapshot diffs like code.
- To check a new Home Assistant beta or a version a user reports, use `./scripts/ha-smoke.sh`: it needs no matching test package.
