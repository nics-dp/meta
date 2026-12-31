"""Check which Renovate pull requests the org preset lets Renovate merge, and how."""

import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONFIGS = {
    name: json.loads((ROOT / name).read_text())
    for name in (
        "renovate-preset.json",
        "renovate-gomod-tidy.json",
        "renovate.json",
        "configs/renovate.json",
    )
}
PRESET = CONFIGS["renovate-preset.json"]


def settings(node, key, path=()):
    """Every place in a config that sets key, as a path, with its value."""
    found = {}
    if isinstance(node, dict):
        for name, value in node.items():
            if name == key:
                found[path] = value
            found |= settings(value, key, (*path, name))
    elif isinstance(node, list):
        for index, value in enumerate(node):
            found |= settings(value, key, (*path, index))
    return found


def everywhere(key):
    """The places that set key in every config of this repository."""
    return {n: found for n, c in CONFIGS.items() if (found := settings(c, key))}


class RenovateAutomergeTests(unittest.TestCase):
    def rule(self):
        rules = [rule for rule in PRESET["packageRules"] if "automerge" in rule]
        self.assertEqual(len(rules), 1)
        return rules[0]

    def test_listed_repositories_automerge_every_update(self):
        rule = self.rule()
        self.assertIs(rule["automerge"], True)
        # Any other matcher would leave out some updates, such as major ones.
        self.assertEqual(set(rule), {"description", "matchRepositories", "automerge"})
        self.assertTrue(rule["matchRepositories"])
        for repository in rule["matchRepositories"]:
            self.assertTrue(
                re.fullmatch(r"nics-dp/[A-Za-z0-9._-]+", repository), repository
            )

    def test_other_repositories_automerge_only_security_fixes(self):
        self.assertEqual(
            settings(PRESET, "automerge"),
            {
                ("vulnerabilityAlerts",): True,
                ("packageRules", PRESET["packageRules"].index(self.rule())): True,
            },
        )
        for name, config in CONFIGS.items():
            if config is not PRESET:
                self.assertNotIn(True, settings(config, "automerge").values(), name)
            for presets in settings(config, "extends").values():
                self.assertFalse([p for p in presets if ":automerge" in p], name)

    def test_failing_checks_block_the_merge(self):
        self.assertEqual(
            everywhere("platformAutomerge"), {"renovate-preset.json": {(): False}}
        )
        self.assertEqual(everywhere("ignoreTests"), {})
        for name, config in CONFIGS.items():
            for presets in settings(config, "extends").values():
                self.assertFalse([p for p in presets if ":skipStatusChecks" in p], name)
        # auto updates the branch when its base moves, so the checks ran on what is merged.
        self.assertEqual(PRESET["rebaseWhen"], "auto")
        # Renovate's own status would count as a check on a PR that has no other.
        self.assertEqual(everywhere("internalChecksAsSuccess"), {})

    def test_merges_with_a_merge_commit(self):
        self.assertEqual(
            everywhere("automergeStrategy"),
            {"renovate-preset.json": {(): "merge-commit"}},
        )


if __name__ == "__main__":
    unittest.main()
