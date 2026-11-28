"""Shared fixtures."""

import pytest

pytest_plugins = "pytest_homeassistant_custom_component"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


@pytest.fixture(autouse=True)
def auto_mock_bluetooth(mock_bluetooth):
    """Let HA's bluetooth stack load without a radio (the tests supply a fake mower)."""
    yield
