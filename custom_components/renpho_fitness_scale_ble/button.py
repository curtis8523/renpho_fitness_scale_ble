"""Buttons that settle an ambiguous weigh-in in one press.

One "Assign to <user>" button per user plus one "Discard weigh-in" button,
all acting on the newest pending (unattributed) measurement. They are only
available while something is pending, so a dashboard card of them shows
exactly when there's a decision to make.
"""

from __future__ import annotations

from typing import Any

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import CONNECTION_BLUETOOTH, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import CONF_USER_ID, CONF_USER_NAME, CONF_USER_PROFILES, DOMAIN
from .const import get_sensor_unique_id
from .coordinator import ScaleDataUpdateCoordinator


class _PendingButton(ButtonEntity):
    """Base: available only while a measurement is pending."""

    _attr_should_poll = False
    _attr_has_entity_name = True

    def __init__(
        self, device_name: str, address: str, coordinator: ScaleDataUpdateCoordinator
    ) -> None:
        self._coordinator = coordinator
        self._attr_device_info = DeviceInfo(
            connections={(CONNECTION_BLUETOOTH, address)},
            name=device_name,
            manufacturer="Renpho",
        )

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            self._coordinator.add_diagnostic_listener(self._handle_change)
        )

    @callback
    def _handle_change(self) -> None:
        self.async_write_ha_state()

    @property
    def available(self) -> bool:
        return self._coordinator.get_newest_pending() is not None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Describe the weigh-in a press would act on."""
        newest = self._coordinator.get_newest_pending()
        if newest is None:
            return {}
        measurement_id, info = newest
        return self._coordinator.format_measurement_for_attribute(
            measurement_id=measurement_id,
            timestamp_iso=info.get("timestamp", ""),
            weight_kg=info.get("weight_kg"),
            body_fat=info.get("body_fat"),
            resistance_1=info.get("resistance_1"),
            resistance_2=info.get("resistance_2"),
            timestamp_display=info.get("timestamp_display"),
        )

    def _newest_pending_id(self) -> str:
        newest = self._coordinator.get_newest_pending()
        if newest is None:
            raise HomeAssistantError("No weigh-in is waiting to be assigned")
        return newest[0]


class ScaleAssignButton(_PendingButton):
    """Assign the newest pending weigh-in to one user."""

    _attr_icon = "mdi:account-check"

    def __init__(
        self,
        device_name: str,
        address: str,
        coordinator: ScaleDataUpdateCoordinator,
        user_id: str,
        user_name: str,
    ) -> None:
        super().__init__(device_name, address, coordinator)
        self._user_id = user_id
        self._attr_name = f"Assign to {user_name}"
        self._attr_unique_id = get_sensor_unique_id(
            device_name, user_id, "assign_pending"
        )

    async def async_press(self) -> None:
        measurement_id = self._newest_pending_id()
        if not self._coordinator.assign_pending_measurement(
            measurement_id, self._user_id
        ):
            raise HomeAssistantError("Couldn't assign the weigh-in (see the log)")


class ScaleDiscardButton(_PendingButton):
    """Drop the newest pending weigh-in (a guest, a pet, a laundry basket)."""

    _attr_icon = "mdi:delete-outline"
    _attr_name = "Discard weigh-in"

    def __init__(
        self, device_name: str, address: str, coordinator: ScaleDataUpdateCoordinator
    ) -> None:
        super().__init__(device_name, address, coordinator)
        self._attr_unique_id = f"{device_name}_discard_pending"

    async def async_press(self) -> None:
        self._coordinator.discard_pending_measurement(self._newest_pending_id())


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Create the assign/discard buttons for this scale."""
    address = entry.unique_id
    assert address is not None
    coordinator: ScaleDataUpdateCoordinator = hass.data[DOMAIN][entry.entry_id]
    entities: list[ButtonEntity] = [
        ScaleAssignButton(
            entry.title,
            address,
            coordinator,
            user[CONF_USER_ID],
            user.get(CONF_USER_NAME, "User"),
        )
        for user in entry.data.get(CONF_USER_PROFILES, [])
    ]
    entities.append(ScaleDiscardButton(entry.title, address, coordinator))
    async_add_entities(entities)
