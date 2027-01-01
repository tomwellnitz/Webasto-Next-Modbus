"""Compare quality_scale.yaml with Home Assistant's current rule list.

Prints rules that are missing or unknown, the open rules per tier and the tier
reached. Exits 1 when the file is out of date or manifest.json claims more.
"""

from __future__ import annotations

import json
import sys
import urllib.request
from pathlib import Path

import yaml

TIERS_URL = (
    "https://raw.githubusercontent.com/home-assistant/developers.home-assistant/"
    "master/docs/core/integration-quality-scale/_includes/tiers.json"
)
INTEGRATION = Path(__file__).resolve().parents[4] / "custom_components/webasto_next_modbus"


def main() -> int:
    """Print the status and return the exit code."""

    with urllib.request.urlopen(TIERS_URL, timeout=20) as response:
        raw_tiers = json.load(response)
    tiers = {
        tier: [rule if isinstance(rule, str) else rule["id"] for rule in rules]
        for tier, rules in raw_tiers.items()
    }
    recorded = yaml.safe_load((INTEGRATION / "quality_scale.yaml").read_text())["rules"]
    status = {
        rule: value if isinstance(value, str) else value["status"]
        for rule, value in recorded.items()
    }
    claimed = json.loads((INTEGRATION / "manifest.json").read_text()).get("quality_scale")

    known = {rule for rules in tiers.values() for rule in rules}
    missing = sorted(known - status.keys())
    unknown = sorted(status.keys() - known)
    print(f"Missing from the file: {', '.join(missing) or 'none'}")
    print(f"No longer a rule:      {', '.join(unknown) or 'none'}")

    reached = None
    blocked = False
    for tier, rules in tiers.items():
        open_rules = [rule for rule in rules if status.get(rule) not in ("done", "exempt")]
        exempt = sum(status.get(rule) == "exempt" for rule in rules)
        print(
            f"{tier:9} {len(rules) - len(open_rules)}/{len(rules)} ({exempt} exempt)"
            + (f", open: {', '.join(open_rules)}" if open_rules else "")
        )
        blocked = blocked or bool(open_rules)
        if not blocked:
            reached = tier

    print(f"Tier reached: {reached or 'none'}; manifest.json claims: {claimed or 'none'}")
    order = [None, *tiers]
    overclaimed = claimed in order and order.index(claimed) > order.index(reached)
    return int(bool(missing or unknown or overclaimed))


if __name__ == "__main__":
    sys.exit(main())
