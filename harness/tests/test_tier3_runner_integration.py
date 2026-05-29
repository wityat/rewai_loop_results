"""Integration tests for tier3_runner — require live cluster and creds.

Run explicitly: RUN_INTEGRATION_TIER3=1 pytest harness/tests/test_tier3_runner_integration.py
"""
import os

import pytest

from harness import tier3_preflight


pytestmark = pytest.mark.skipif(
    os.environ.get("RUN_INTEGRATION_TIER3") != "1",
    reason="Set RUN_INTEGRATION_TIER3=1 to run live-cluster integration tests",
)


def test_live_check_pod_running():
    ok, diag = tier3_preflight.check_pod_running()
    assert ok, f"live cluster check failed: {diag}"


def test_live_check_pod_has_git():
    ok, diag = tier3_preflight.check_pod_has_git()
    assert ok, f"git missing in live pod: {diag}"
