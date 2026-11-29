"""Per-user matching settings as number entities.

- "<user>'s usual weight": what a reading is compared against while the user
  has no weigh-ins yet. 0 = not set (then every reading could be theirs).
- "<user>'s match tolerance": a fixed ± window replacing the adaptive one.
  0 = automatic.

Both are shown and entered in the scale's display unit and stored in kg. The
attributes show what matching currently uses for the user, so the automatic
window can be read before deciding to override it.
"""

from __future__ import annotations

from typing import Any

from homeassistant.components.number import (
    NumberDeviceClass,
    NumberEntity,
    NumberMode,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory, UnitOfMass
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import CONNECTION_BLUETOOTH, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util.unit_conversion import MassConverter

from .const import (
    CONF_SCALE_DISPLAY_UNIT,
    CONF_TOLERANCE_KG,
    CONF_USER_ID,
    CONF_USER_NAME,
    CONF_USER_PROFILES,
    CONF_USUAL_WEIGHT_KG,
    DOMAIN,
    get_sensor_unique_id,
)
from .coordinator import ScaleDataUpdateCoordinator
from .matching import SOURCE_HISTORY, SOURCE_UNKNOWN, SOURCE_USUAL_WEIGHT

_SOURCE_LABELS = {
    SOURCE_HISTORY: "recent weigh-ins",
    SOURCE_USUAL_WEIGHT: "usual weight",
    SOURCE_UNKNOWN: "nothing yet, so any reading could be theirs",
}

# (name suffix, icon, max in kg, max in lb) per setting.
_SETTINGS: dict[str, tuple[str, str, float, float]] = {
    CONF_USUAL_WEIGHT_KG: ("usual weight", "mdi:scale-bathroom", 250.0, 550.0),
    CONF_TOLERANCE_KG: ("match tolerance", "mdi:plus-minus-variant", 15.0, 33.0),
}


class ScaleUserSettingNumber(NumberEntity):
    """One per-user matching setting."""

    _attr_should_poll = False
    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.CONFIG
    _attr_device_class = NumberDeviceClass.WEIGHT
    _attr_mode = NumberMode.BOX
    _attr_native_min_value = 0.0
    _attr_native_step = 0.1

    def __init__(
        self,
        device_name: str,
        address: str,
        coordinator: ScaleDataUpdateCoordinator,
        user_id: str,
        user_name: str,
        key: str,
        display_unit: str,
    ) -> None:
        suffix, icon, max_kg, max_lb = _SETTINGS[key]
        self._coordinator = coordinator
        self._user_id = user_id
        self._key = key
        self._unit = (
            UnitOfMass.POUNDS
            if display_unit == UnitOfMass.POUNDS
            else UnitOfMass.KILOGRAMS
        )
        self._attr_name = f"{user_name}'s {suffix}"
        self._attr_icon = icon
        self._attr_native_unit_of_measurement = self._unit
        self._attr_native_max_value = (
            max_lb if self._unit == UnitOfMass.POUNDS else max_kg
        )
        self._attr_unique_id = get_sensor_unique_id(device_name, user_id, key)
        self._attr_device_info = DeviceInfo(
            connections={(CONNECTION_BLUETOOTH, address)},
            name=device_name,
            manufacturer="Renpho",
        )

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        # Settings changes and (re)assignments poke the diagnostic listeners;
        # a new weigh-in for this user arrives on the user listener. Either
        # can move the reference/window shown in the attributes.
        self.async_on_remove(
            self._coordinator.add_diagnostic_listener(self._handle_change)
        )
        self.async_on_remove(
            self._coordinator.add_user_listener(
                self._user_id, lambda _data: self._handle_change()
            )
        )

    @callback
    def _handle_change(self) -> None:
        self.async_write_ha_state()

    def _from_kg(self, value_kg: float) -> float:
        if self._unit == UnitOfMass.KILOGRAMS:
            return value_kg
        return MassConverter.convert(value_kg, UnitOfMass.KILOGRAMS, self._unit)

    def _to_kg(self, value: float) -> float:
        if self._unit == UnitOfMass.KILOGRAMS:
            return value
        return MassConverter.convert(value, self._unit, UnitOfMass.KILOGRAMS)

    @property
    def native_value(self) -> float:
        value_kg = self._coordinator.get_user_setting_kg(self._user_id, self._key)
        return round(self._from_kg(value_kg), 1) if value_kg else 0.0

    async def async_set_native_value(self, value: float) -> None:
        self._coordinator.set_user_setting_kg(
            self._user_id, self._key, self._to_kg(value) if value > 0 else None
        )

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        ref = self._coordinator.get_user_reference(self._user_id)
        if ref is None:
            return {}
        attrs: dict[str, Any] = {"compared_against": _SOURCE_LABELS[ref.source]}
        if ref.reference_kg is not None:
            attrs["reference_weight"] = round(self._from_kg(ref.reference_kg), 1)
        if ref.tolerance_kg is not None:
            attrs["current_tolerance"] = round(self._from_kg(ref.tolerance_kg), 1)
        if self._key == CONF_TOLERANCE_KG:
            attrs["mode"] = "fixed" if ref.tolerance_is_override else "automatic"
        return attrs


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Create the per-user matching settings for this scale."""
    address = entry.unique_id
    assert address is not None
    coordinator: ScaleDataUpdateCoordinator = hass.data[DOMAIN][entry.entry_id]
    display_unit = entry.data.get(CONF_SCALE_DISPLAY_UNIT, UnitOfMass.KILOGRAMS)
    async_add_entities(
        ScaleUserSettingNumber(
            entry.title,
            address,
            coordinator,
            user[CONF_USER_ID],
            user.get(CONF_USER_NAME, "User"),
            key,
            display_unit,
        )
        for user in entry.data.get(CONF_USER_PROFILES, [])
        for key in _SETTINGS
    )
