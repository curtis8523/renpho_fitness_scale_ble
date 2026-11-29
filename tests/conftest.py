"""Shared fixtures for the Home Assistant tests (pytest-homeassistant-custom-component)."""

from __future__ import annotations

from collections.abc import Generator
from unittest.mock import patch

import pytest


@pytest.fixture
def no_bluetooth() -> Generator[None]:
    """Set the integration up without any Bluetooth hardware.

    The scale client never starts: these tests drive the coordinator's
    pending/assign paths directly.
    """
    base = "custom_components.renpho_fitness_scale_ble"
    with (
        patch(f"{base}.close_stale_connections_by_address"),
        patch(f"{base}.ScaleDataUpdateCoordinator.check_bluetooth_available"),
        patch(f"{base}.ScaleDataUpdateCoordinator.async_start"),
        patch(f"{base}.ScaleDataUpdateCoordinator.async_stop"),
        patch(f"{base}.bluetooth.async_rediscover_address"),
        patch("homeassistant.setup.async_process_deps_reqs"),
    ):
        yield


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(no_bluetooth, enable_custom_integrations):
    """Load integrations from custom_components/ in every test.

    Taking ``no_bluetooth`` first sets its patches up before the ``hass``
    fixture and tears them down after it, so config entries still unload
    cleanly at the end of a test.
    """
    return
