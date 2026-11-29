"""Assign/Discard buttons, per-user matching settings, services and the
"who weighed in?" notification, against a real Home Assistant test instance.
"""

from __future__ import annotations

import re
from datetime import timedelta
from unittest.mock import MagicMock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from multi_user_scale_core import (
    RouterConfig,
    UserProfile,
    WeightMeasurement,
    WeightRouter,
)
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.renpho_fitness_scale_ble.const import (
    CONF_PENDING_STATE,
    CONF_ROUTER_STATE,
    CONF_USER_PROFILES,
    DOMAIN,
)

ADDRESS = "AA:BB:CC:DD:EE:FF"
PENDING_ID = "0123456789abcdef0123456789abcdef"


def _router_state() -> dict:
    router = WeightRouter(config=RouterConfig(keep_history_forever=True))
    router.set_users([UserProfile("alice", "Alice"), UserProfile("bob", "Bob")])
    now = dt_util.utcnow()
    for weight, days in ((105.0, 2), (105.4, 1)):
        router.record_measurement_for_user(
            "alice",
            WeightMeasurement(
                weight_kg=weight,
                timestamp=now - timedelta(days=days),
                source_id=ADDRESS,
            ),
        )
    return router.to_dict()


def _pending_state(weight_kg: float = 106.3) -> dict:
    ts = dt_util.utcnow() - timedelta(minutes=5)
    raw = WeightMeasurement(
        weight_kg=weight_kg, timestamp=ts, source_id=ADDRESS, measurement_id=PENDING_ID
    )
    return {
        PENDING_ID: {
            "weight_kg": weight_kg,
            "resistance_1": None,
            "resistance_2": None,
            "body_fat": None,
            "panel": None,
            "timestamp": ts.isoformat(),
            "timestamp_display": "Nov 29, 2026 at 8:29:30 AM",
            "candidates": ["alice", "bob"],
            "raw_measurement": raw.to_dict(),
            "notified_mobile_services": [],
        }
    }


def _entry(pending: bool = True) -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        title=ADDRESS,
        unique_id=ADDRESS,
        version=1,
        minor_version=2,
        data={
            "protocol": "x55aa",
            "scale_display_unit": "lb",
            "last_synced_display_unit": "lb",
            "keep_history_forever": True,
            CONF_USER_PROFILES: [
                {"user_id": "alice", "name": "Alice", "body_metrics_enabled": False},
                {"user_id": "bob", "name": "Bob", "body_metrics_enabled": False},
            ],
            CONF_ROUTER_STATE: _router_state(),
            CONF_PENDING_STATE: _pending_state() if pending else {},
        },
    )


async def _setup(hass: HomeAssistant, entry: MockConfigEntry):
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return hass.data[DOMAIN][entry.entry_id]


def _eid(hass: HomeAssistant, domain: str, unique_id: str) -> str:
    entity_id = er.async_get(hass).async_get_entity_id(domain, DOMAIN, unique_id)
    assert entity_id, f"no {domain} with unique_id {unique_id}"
    return entity_id


def _profile(entry: MockConfigEntry, user_id: str) -> dict:
    return next(p for p in entry.data[CONF_USER_PROFILES] if p["user_id"] == user_id)


async def test_assign_button_settles_the_newest_weigh_in(hass: HomeAssistant) -> None:
    entry = _entry()
    coordinator = await _setup(hass, entry)
    assign_bob = _eid(hass, "button", f"{ADDRESS}_bob_assign_pending")
    discard = _eid(hass, "button", f"{ADDRESS}_discard_pending")

    state = hass.states.get(assign_bob)
    assert state.state != "unavailable"
    assert state.attributes["measurement_id"] == PENDING_ID
    assert state.attributes["weight_unit"] == "lb"
    assert state.attributes["weight"] == pytest.approx(234.35, abs=0.01)

    await hass.services.async_call(
        "button", "press", {"entity_id": assign_bob}, blocking=True
    )
    await hass.async_block_till_done()

    assert coordinator.get_pending_measurements() == {}
    assert entry.data[CONF_PENDING_STATE] == {}
    assert [m.weight_kg for m in coordinator.get_recent_user_history("bob")] == [106.3]
    assert hass.states.get(assign_bob).state == "unavailable"
    assert hass.states.get(discard).state == "unavailable"


async def test_discard_button_drops_the_weigh_in(hass: HomeAssistant) -> None:
    entry = _entry()
    coordinator = await _setup(hass, entry)
    discard = _eid(hass, "button", f"{ADDRESS}_discard_pending")

    await hass.services.async_call(
        "button", "press", {"entity_id": discard}, blocking=True
    )

    assert coordinator.get_pending_measurements() == {}
    assert coordinator.get_recent_user_history("bob") == []
    assert len(coordinator.get_recent_user_history("alice")) == 2


async def test_buttons_unavailable_with_nothing_pending(hass: HomeAssistant) -> None:
    await _setup(hass, _entry(pending=False))
    for unique_id in (f"{ADDRESS}_alice_assign_pending", f"{ADDRESS}_discard_pending"):
        assert hass.states.get(_eid(hass, "button", unique_id)).state == "unavailable"


async def test_usual_weight_stops_a_new_user_matching_everything(
    hass: HomeAssistant,
) -> None:
    entry = _entry(pending=False)
    coordinator = await _setup(hass, entry)
    usual_bob = _eid(hass, "number", f"{ADDRESS}_bob_usual_weight_kg")

    assert coordinator._compute_pending_candidates(106.3) == ["alice", "bob"]
    state = hass.states.get(usual_bob)
    assert float(state.state) == 0
    assert state.attributes["unit_of_measurement"] == "lb"
    assert state.attributes["compared_against"].startswith("nothing yet")

    await hass.services.async_call(
        "number",
        "set_value",
        {"entity_id": usual_bob, "value": 143.3},
        blocking=True,
    )

    assert _profile(entry, "bob")["usual_weight_kg"] == pytest.approx(65.0, abs=0.01)
    assert float(hass.states.get(usual_bob).state) == pytest.approx(143.3)
    assert hass.states.get(usual_bob).attributes["compared_against"] == "usual weight"
    assert coordinator._compute_pending_candidates(106.3) == ["alice"]
    assert coordinator._compute_pending_candidates(65.5) == ["bob"]

    # 0 clears it again.
    await hass.services.async_call(
        "number", "set_value", {"entity_id": usual_bob, "value": 0}, blocking=True
    )
    assert "usual_weight_kg" not in _profile(entry, "bob")
    assert coordinator._compute_pending_candidates(106.3) == ["alice", "bob"]


async def test_tolerance_override(hass: HomeAssistant) -> None:
    entry = _entry(pending=False)
    coordinator = await _setup(hass, entry)
    tolerance_alice = _eid(hass, "number", f"{ADDRESS}_alice_tolerance_kg")

    state = hass.states.get(tolerance_alice)
    assert float(state.state) == 0
    assert state.attributes["mode"] == "automatic"
    assert state.attributes["compared_against"] == "recent weigh-ins"
    assert state.attributes["current_tolerance"] > 0
    assert coordinator._evaluate_candidates(107.5)[0].user_id == "alice"

    await hass.services.async_call(
        "number",
        "set_value",
        {"entity_id": tolerance_alice, "value": 2.0},
        blocking=True,
    )

    state = hass.states.get(tolerance_alice)
    assert state.attributes["mode"] == "fixed"
    assert state.attributes["current_tolerance"] == pytest.approx(2.0)
    assert _profile(entry, "alice")["tolerance_kg"] == pytest.approx(0.907, abs=0.001)
    # 107.5 kg is ~2.3 kg from alice's ~105.2 kg: outside a 2 lb window.
    assert [c.user_id for c in coordinator._evaluate_candidates(107.5)] == ["bob"]


async def test_services_default_to_newest_and_accept_names(hass: HomeAssistant) -> None:
    entry = _entry()
    coordinator = await _setup(hass, entry)
    device = dr.async_get(hass).async_get_device_by_connection(
        (dr.CONNECTION_BLUETOOTH, ADDRESS), entry.entry_id
    )

    await hass.services.async_call(
        DOMAIN,
        "assign_measurement",
        {"device_id": device.id, "user_id": "Bob"},
        blocking=True,
    )
    assert coordinator.get_pending_measurements() == {}
    assert len(coordinator.get_recent_user_history("bob")) == 1

    with pytest.raises(HomeAssistantError, match="No weigh-in"):
        await hass.services.async_call(
            DOMAIN, "discard_measurement", {"device_id": device.id}, blocking=True
        )


async def test_discard_service(hass: HomeAssistant) -> None:
    entry = _entry()
    coordinator = await _setup(hass, entry)
    device = dr.async_get(hass).async_get_device_by_connection(
        (dr.CONNECTION_BLUETOOTH, ADDRESS), entry.entry_id
    )
    await hass.services.async_call(
        DOMAIN,
        "discard_measurement",
        {"device_id": device.id, "measurement_id": PENDING_ID},
        blocking=True,
    )
    assert coordinator.get_pending_measurements() == {}


async def test_notification_points_at_buttons_not_yaml(hass: HomeAssistant) -> None:
    entry = _entry()
    coordinator = await _setup(hass, entry)
    device_registry = dr.async_get(hass)
    device = device_registry.async_get_device_by_connection(
        (dr.CONNECTION_BLUETOOTH, ADDRESS), entry.entry_id
    )
    device_registry.async_update_device(device.id, name_by_user="Bathroom Scale")

    notifications = MagicMock()
    with patch(
        "custom_components.renpho_fitness_scale_ble.coordinator.persistent_notification",
        notifications,
    ):
        await coordinator._create_ambiguous_notification(PENDING_ID)

    _hass, message = notifications.create.call_args.args
    title = notifications.create.call_args.kwargs["title"]
    assert title == "Bathroom Scale: who weighed in?"
    assert "234.4 lb" in message
    assert re.search(
        r"\*\*Alice\*\*: 2\.\d lb from their recent weight of 23[12]\.\d lb "
        r"\(inside their ±\d+\.\d lb window\)",
        message,
    ), message
    assert "**Bob**: no weigh-ins yet" in message
    assert f"[Bathroom Scale](/config/devices/device/{device.id})" in message
    assert "**Assign to Alice** or **Assign to Bob**" in message
    assert "set the usual weight for Bob" in message
    assert "Developer Tools" not in message
    assert "action:" not in message

    # Once Bob has a usual weight far away, he's no longer a candidate at all.
    coordinator.set_user_setting_kg("bob", "usual_weight_kg", 65.0)
    assert coordinator._compute_pending_candidates(106.3) == ["alice"]


async def test_pending_notification_comes_back_after_restart(
    hass: HomeAssistant,
) -> None:
    """Persistent notifications are in memory only; a stored pending weigh-in
    gets its notification back at setup (without pinging phones again), and
    assigning it dismisses it."""
    from homeassistant.components import persistent_notification

    entry = _entry()
    coordinator = await _setup(hass, entry)
    notification_id = coordinator._notification_id(PENDING_ID)

    notifications = persistent_notification._async_get_or_create_notifications(hass)
    assert notification_id in notifications
    assert "**Assign to Alice**" in notifications[notification_id]["message"]

    with patch.object(
        coordinator, "_send_mobile_notifications_for_ambiguous_measurement"
    ) as send_mobile:
        await coordinator.async_restore_pending_notifications()
    send_mobile.assert_not_called()

    await hass.services.async_call(
        "button",
        "press",
        {"entity_id": _eid(hass, "button", f"{ADDRESS}_alice_assign_pending")},
        blocking=True,
    )
    await hass.async_block_till_done()  # dismiss() is queued as a job
    assert notification_id not in notifications
