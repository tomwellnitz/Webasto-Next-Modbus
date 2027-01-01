---
name: quality-scale
description: Re-assess this integration against Home Assistant's Integration Quality Scale (Bronze, Silver, Gold, Platinum) with evidence for every rule, and update quality_scale.yaml. Use when the user asks for a quality rating, quality scale check, "Qualitätsbewertung" or "welche Stufe haben wir", before a release that claims a tier, or when Home Assistant changes the rules.
argument-hint: "[rule or tier, default: all]"
---

# Assess the integration quality scale

Scope: `$ARGUMENTS` (a rule, a tier, or everything when empty).

`quality_scale.yaml` and the tier in `manifest.json` are claims to test, not evidence. Nobody at Home Assistant reviews a custom integration, so this assessment is the only check on them.

## 1. Get the current rules

Rules change; read the live text, never grade from memory. From the repo root:

```bash
uv run python .claude/skills/quality-scale/scripts/scale_status.py   # rules missing from or unknown to the YAML, tier reached, manifest tier
git clone -q --depth 1 --filter=blob:none --sparse https://github.com/home-assistant/developers.home-assistant.git <scratch>/ha-dev
git -C <scratch>/ha-dev sparse-checkout set docs/core/integration-quality-scale
```

Read every rule in scope in `docs/core/integration-quality-scale/rules/`, **including the front matter** (`test-coverage` has its 95% only in the title), the warnings, and the "Exceptions" section. `_includes/tiers.json` lists the tiers and sub-checks.

## 2. Collect evidence

Run these in parallel:

- `uv run pytest -n auto --cov -q`: coverage per module (`test-coverage`, `config-flow-test-coverage`).
- `uv run mypy custom_components/webasto_next_modbus` (`strict-typing`).
- Read the integration, both translations, `icons.json`, `services.yaml`, `tests/test_config_flow.py`, `README.md` and the user docs. `tests/snapshots/` shows each entity's device class, category and default state for both models.

These rules look done and often are not:

| Rule | Check |
| :--- | :--- |
| `config-flow` | Every field of every step (user, reconfigure, reauth, options) has a `data_description`; connection data is in `entry.data`, the rest in `entry.options`. |
| `config-flow-test-coverage` | `config_flow.py` at 100%, `# pragma: no cover` counted as uncovered. Each error is followed by a successful finish, the created entry's unique ID is asserted, a duplicate is rejected. |
| `test-coverage` | Every module above 95%, not the total. `fail_under` in `pyproject.toml` is not the rule's threshold. |
| `strict-typing` | `WebastoConfigEntry` everywhere; mypy accepts a bare `ConfigEntry`, so grep for it. |
| `docs-*-parameters` | Compare each form field with the docs, by the label the user sees in `en.json`. |
| `discovery` | All methods the rule lists, DHCP hostname and MAC prefix included, not only mDNS. |
| `entity-device-class`, `icon-translations` | Each entity of both models; an icon that only repeats the device class's own is a remark. |

## 3. Grade

- **done**: the rule text is met, shown by `file:line`, a test or a command result.
- **todo**: any "must", sub-check or threshold is missed, for either model. No partial credit.
- **exempt**: the rule's own "Exceptions" section applies, and the reason is a checked fact. "We don't do this" is a todo.
- Could not be checked (needs a real wallbox, for example): keep the old status and report it as unverified.

A missed "should" or style hint is a remark on a done rule. For the custom-integration differences, judge the intent: docs live in this repo, brand images in `brand/`, texts in `translations/en.json`.

A tier counts only when all its rules and all lower tiers are done or exempt; one open Bronze rule means no tier.

Before reporting, try to refute each todo and each exempt once: reread the rule and the code it names.

## 4. Record and report

Update `quality_scale.yaml` (a `comment` saying what is missing on each todo, the reason on each exempt), then rerun `scale_status.py`. Leave the code, the docs and the tier in `manifest.json` alone unless the maintainer asks: fixing the gaps or lowering the tier is their decision. `docs/architecture.md` and `AGENTS.md` name the tier too.

Report in the language of the conversation:

1. Claimed tier and tier reached, in one sentence.
2. Open rules by tier: what is missing, evidence, fix, effort.
3. Exemptions and whether they hold; remarks; what stayed unverified.
4. The shortest path back to the claimed tier, and the decision the maintainer has to make.
