"""Who-stepped-on matching with per-user overrides.

This mirrors ``WeightRouter.evaluate_measurement`` from multi-user-scale-core
and adds two per-user settings the library has no notion of:

- **usual weight**: a reference weight for a user who has no weigh-ins yet.
  Without it, a user with no history matches *every* reading, so a household
  with one brand-new user sees every weigh-in come back ambiguous.
- **tolerance override**: a fixed ± window replacing the library's adaptive
  tolerance for that user.

With neither setting in use the result is the same as the library's.

No Home Assistant imports, so it can be unit tested on its own.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime

from multi_user_scale_core import RouterConfig, WeightMeasurement
from multi_user_scale_core.tolerance import (
    calculate_base_tolerance,
    calculate_final_tolerance,
    calculate_reference_weight,
)

SOURCE_HISTORY = "history"
SOURCE_USUAL_WEIGHT = "usual_weight"
SOURCE_UNKNOWN = "unknown"


@dataclass(frozen=True)
class UserMatchSettings:
    """Per-user inputs to matching. ``None`` means "not set"."""

    user_id: str
    usual_weight_kg: float | None = None
    tolerance_kg: float | None = None


@dataclass(frozen=True)
class UserReference:
    """What a reading is compared against for one user.

    ``reference_kg`` and ``tolerance_kg`` are ``None`` only for
    ``SOURCE_UNKNOWN`` (no history and no usual weight).
    """

    user_id: str
    source: str
    reference_kg: float | None
    tolerance_kg: float | None
    tolerance_is_override: bool


@dataclass(frozen=True)
class CandidateMatch:
    """A user who could have made a reading."""

    user_id: str
    source: str
    reference_kg: float | None = None
    tolerance_kg: float | None = None
    distance_kg: float | None = None


def user_reference(
    settings: UserMatchSettings,
    history: list[WeightMeasurement],
    now: datetime,
    config: RouterConfig,
) -> UserReference:
    """Return the reference weight and ± window used for one user at ``now``."""
    override = settings.tolerance_kg if _positive(settings.tolerance_kg) else None

    reference = (
        calculate_reference_weight(history, now, config.reference_window_days)
        if history
        else None
    )
    if reference is not None:
        tolerance = override or calculate_final_tolerance(
            measurements=history,
            reference_weight=reference,
            reference_time=now,
            tolerance_percentage=config.tolerance_percentage,
            min_tolerance_kg=config.min_tolerance_kg,
            min_measurements_for_adaptive=config.min_measurements_for_adaptive,
            variance_window_days=config.variance_window_days,
        )
        return UserReference(
            settings.user_id, SOURCE_HISTORY, reference, tolerance, bool(override)
        )

    if _positive(settings.usual_weight_kg):
        usual = float(settings.usual_weight_kg)  # type: ignore[arg-type]
        tolerance = override or max(
            config.min_tolerance_kg,
            calculate_base_tolerance(usual, config.tolerance_percentage),
        )
        return UserReference(
            settings.user_id, SOURCE_USUAL_WEIGHT, usual, tolerance, bool(override)
        )

    return UserReference(settings.user_id, SOURCE_UNKNOWN, None, None, False)


def evaluate_candidates(
    weight_kg: float,
    now: datetime,
    users: Iterable[UserMatchSettings],
    history_for: Callable[[str], list[WeightMeasurement]],
    config: RouterConfig,
) -> list[CandidateMatch]:
    """Rank the users who could have made a reading of ``weight_kg``.

    Users with a reference (history or usual weight) match when the reading is
    within their tolerance; they come first, closest first, and, like the
    library, any farther than ``prune_margin_kg`` behind the closest are
    dropped. Users with no reference at all come last: nothing rules them out.
    """
    matched: list[CandidateMatch] = []
    unknown: list[CandidateMatch] = []

    for settings in users:
        ref = user_reference(settings, history_for(settings.user_id), now, config)
        if ref.source == SOURCE_UNKNOWN:
            unknown.append(CandidateMatch(settings.user_id, SOURCE_UNKNOWN))
            continue
        distance = abs(weight_kg - ref.reference_kg)  # type: ignore[operator]
        if distance <= ref.tolerance_kg:  # type: ignore[operator]
            matched.append(
                CandidateMatch(
                    user_id=settings.user_id,
                    source=ref.source,
                    reference_kg=ref.reference_kg,
                    tolerance_kg=ref.tolerance_kg,
                    distance_kg=distance,
                )
            )

    matched.sort(key=lambda match: match.distance_kg)  # type: ignore[arg-type, return-value]
    if config.enable_pruning and matched:
        cutoff = matched[0].distance_kg + config.prune_margin_kg  # type: ignore[operator]
        matched = [m for m in matched if m.distance_kg <= cutoff]  # type: ignore[operator]

    return matched + unknown


def _positive(value: float | None) -> bool:
    return value is not None and value > 0
