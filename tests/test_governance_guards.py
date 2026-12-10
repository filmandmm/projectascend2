"""AEGIS Governance guards: Golden Path Registry, doc traceability, and zero silently skipped tests."""

from __future__ import annotations

import json
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_golden_path_registry_modules_and_tests_exist():
    reg = json.loads((REPO_ROOT / "docs" / "GOLDEN_PATHS.json").read_text(encoding="utf-8"))
    owners = reg["owners"]
    expected = {
        "config", "profile", "storage", "extract", "policy",
        "rank", "measure", "coverage", "outcomes", "visibility", "web",
    }
    assert set(owners.keys()) == expected
    for owner, meta in owners.items():
        mod_path = REPO_ROOT / meta["module"]
        assert mod_path.exists(), f"Missing canonical owner module for {owner}: {mod_path}"
        if "config" in meta:
            assert (REPO_ROOT / meta["config"]).exists(), f"Missing config for {owner}"
        for test_file in meta["protected_by"]:
            assert (REPO_ROOT / test_file).exists(), f"Missing protecting test for {owner}: {test_file}"


def test_required_aegis_documentation_exists():
    for rel in ("AGENTS.md", "docs/GOLDEN_PATHS.json", "docs/ADRS.md", "docs/CEDRIC_JUDGMENT.md", "docs/WINDOWS_INSTALL.md"):
        p = REPO_ROOT / rel
        assert p.exists() and p.stat().st_size > 200, f"Missing or empty governance doc: {rel}"


def test_zero_silently_skipped_tests_in_suite():
    """Fails CI if any test file introduces pytest.mark.skip / pytest.skip to silence an invariant."""
    skip_rx = re.compile(r"\bpytest\.(?:mark\.)?skip(?:if)?\b")
    offenders: list[str] = []
    for path in (REPO_ROOT / "tests").glob("test_*.py"):
        if path.name == "test_governance_guards.py":
            continue
        if skip_rx.search(path.read_text(encoding="utf-8")):
            offenders.append(path.name)
    assert offenders == [], f"Silently skipped tests forbidden by AEGIS: {offenders}"
