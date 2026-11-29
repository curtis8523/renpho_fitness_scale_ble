"""Tests for the who-stepped-on matching (no Home Assistant needed).

Loads ``matching.py`` straight from its file so the integration package's
``__init__`` (which imports Home Assistant) isn't run.
"""

from __future__ import annotations

import importlib.util
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from multi_user_scale_core import (
    RouterConfig,
    UserProfile,
    WeightMeasurement,
    WeightRouter,
)

_PATH = (
    Path(__file__).resolve().parents[1]
    / "custom_components"
    / "renpho_fitness_scale_ble"
    / "matching.py"
)
_spec = importlib.util.spec_from_file_location("renpho_matching", _PATH)
matching = importlib.util.module_from_spec(_spec)
sys.modules["renpho_matching"] = matching
_spec.loader.exec_module(matching)

NOW = datetime(2026, 11, 29, 15, 30, tzinfo=timezone.utc)
CONFIG = RouterConfig()


def _history(*weights_days_ago: tuple[float, float]) -> list[WeightMeasurement]:
    return sorted(
        (
            WeightMeasurement(
                weight_kg=w, timestamp=NOW - timedelta(days=d), source_id="scale"
            )
            for w, d in weights_days_ago
        ),
        key=lambda m: m.timestamp,
    )


def _evaluate(weight_kg, users, histories, config=CONFIG):
    return matching.evaluate_candidates(
        weight_kg, NOW, users, lambda uid: histories.get(uid, []), config
    )


def _ids(matches):
    return [m.user_id for m in matches]


ALICE = _history((105.0, 2), (105.4, 1))  # two recent weigh-ins around 105 kg
CAROL = _history((80.0, 3), (80.6, 1))


def test_user_without_history_matches_every_reading():
    """The upstream behaviour this fork exists to fix, kept when nothing is set."""
    users = [matching.UserMatchSettings("alice"), matching.UserMatchSettings("bob")]
    result = _evaluate(106.3, users, {"alice": ALICE})
    assert _ids(result) == ["alice", "bob"]
    assert result[1].source == matching.SOURCE_UNKNOWN


def test_usual_weight_rules_out_a_user_without_history():
    users = [
        matching.UserMatchSettings("alice"),
        matching.UserMatchSettings("bob", usual_weight_kg=65.0),
    ]
    assert _ids(_evaluate(106.3, users, {"alice": ALICE})) == ["alice"]
    bob_only = _evaluate(65.8, users, {"alice": ALICE})
    assert _ids(bob_only) == ["bob"]
    assert bob_only[0].source == matching.SOURCE_USUAL_WEIGHT
    assert bob_only[0].reference_kg == 65.0


def test_usual_weight_is_ignored_once_there_is_history():
    users = [matching.UserMatchSettings("alice", usual_weight_kg=60.0)]
    result = _evaluate(105.5, users, {"alice": ALICE})
    assert _ids(result) == ["alice"]
    assert result[0].source == matching.SOURCE_HISTORY
    assert result[0].reference_kg == pytest.approx(105.2, abs=0.2)


def test_tolerance_override_narrows_and_widens():
    histories = {"alice": ALICE}
    automatic = _evaluate(107.5, [matching.UserMatchSettings("alice")], histories)
    assert _ids(automatic) == ["alice"]  # within the automatic window

    narrow = [matching.UserMatchSettings("alice", tolerance_kg=1.0)]
    assert _evaluate(107.5, narrow, histories) == []

    wide = [matching.UserMatchSettings("alice", tolerance_kg=10.0)]
    result = _evaluate(113.0, wide, histories)
    assert _ids(result) == ["alice"]
    assert result[0].tolerance_kg == 10.0


@pytest.mark.parametrize("unset", [None, 0, 0.0])
def test_zero_or_missing_settings_mean_not_set(unset):
    users = [
        matching.UserMatchSettings("alice", tolerance_kg=unset),
        matching.UserMatchSettings("bob", usual_weight_kg=unset, tolerance_kg=unset),
    ]
    result = _evaluate(106.0, users, {"alice": ALICE})
    assert _ids(result) == ["alice", "bob"]
    assert result[1].source == matching.SOURCE_UNKNOWN


def test_usual_weight_window_uses_the_base_tolerance():
    ref = matching.user_reference(
        matching.UserMatchSettings("bob", usual_weight_kg=65.0), [], NOW, CONFIG
    )
    assert ref.source == matching.SOURCE_USUAL_WEIGHT
    assert ref.tolerance_kg == pytest.approx(65.0 * CONFIG.tolerance_percentage)
    assert ref.tolerance_is_override is False

    fixed = matching.user_reference(
        matching.UserMatchSettings("bob", usual_weight_kg=65.0, tolerance_kg=2.0),
        [],
        NOW,
        CONFIG,
    )
    assert fixed.tolerance_kg == 2.0
    assert fixed.tolerance_is_override is True


def test_pruning_drops_users_far_behind_the_closest():
    users = [
        matching.UserMatchSettings("alice"),
        matching.UserMatchSettings("dave", usual_weight_kg=100.0, tolerance_kg=10.0),
    ]
    # alice is ~0.3 kg away, dave 5.5 kg: beyond the 3 kg prune margin.
    assert _ids(_evaluate(105.5, users, {"alice": ALICE})) == ["alice"]
    no_pruning = RouterConfig(enable_pruning=False)
    assert _ids(_evaluate(105.5, users, {"alice": ALICE}, no_pruning)) == [
        "alice",
        "dave",
    ]


@pytest.mark.parametrize("weight", [64.0, 79.0, 80.5, 83.0, 104.0, 105.3, 108.0])
def test_matches_the_library_when_no_settings_are_used(weight):
    histories = {"alice": ALICE, "carol": CAROL}
    router = WeightRouter(config=CONFIG, now_provider=lambda: NOW)
    router.set_users([UserProfile(uid, uid) for uid in ("alice", "bob", "carol")])
    for uid, history in histories.items():
        for measurement in history:
            router.record_measurement_for_user(uid, measurement)
    expected = router.evaluate_measurement(
        WeightMeasurement(weight_kg=weight, timestamp=NOW, source_id="scale")
    )

    users = [matching.UserMatchSettings(uid) for uid in ("alice", "bob", "carol")]
    result = _evaluate(weight, users, histories)

    assert _ids(result) == [c.user_id for c in expected]
    for ours, theirs in zip(result, expected):
        if theirs.reference_weight_kg is None:
            assert ours.reference_kg is None
        else:
            assert ours.reference_kg == pytest.approx(theirs.reference_weight_kg)
            assert ours.tolerance_kg == pytest.approx(theirs.tolerance_kg)
