"""Pytest fixtures for the Contract Kit test helpers.

Pytest loads this module through the ``pytest11`` entry point when the package is installed.
The fixtures return the same context managers as ``lupaxa.contract_kit.testing``.
"""

from __future__ import annotations

import pytest

from lupaxa.contract_kit.testing import expect_success as expect_success_helper
from lupaxa.contract_kit.testing import expect_violation as expect_violation_helper


@pytest.fixture
def expect_violation():  # type: ignore[no-untyped-def]
    """Return ``expect_violation`` for the current test."""
    return expect_violation_helper


@pytest.fixture
def expect_success():  # type: ignore[no-untyped-def]
    """Return ``expect_success`` for the current test."""
    return expect_success_helper
