from __future__ import annotations
from dataclasses import dataclass
from enum import IntEnum, auto
from typing import Callable, TYPE_CHECKING

# prevents circular imports with combatcalculator.py
if TYPE_CHECKING:
    from .combatcalculator import CombatantState


class Timing(IntEnum):
    """The condition passes, declared in the order they run, so timings
    compare directly: an earlier pass is a smaller value.

    SOT_GRANT runs while the start-of-turn grants are the only effects
    distributed, and decides which of them are applied. The engine only knows the
    state at combat, and units may have moved or lost HP since the start of turn,
    so only the user's answers resolve that early. STATIC is what is fixed once
    the grants are applied.

    EACH_STRIKE is not a pass: its conditions change as strikes land, so
    holds_now checks them again before every strike."""

    SOT_GRANT = auto()
    STATIC = auto()
    POST_AOE = auto()
    POST_COMBAT_STATS = auto()
    POST_STRIKE_SEQUENCE = auto()
    EACH_STRIKE = auto()

# ── evaluator functions ──────────────────────────────────────────────────────


def _evaluate_unit_initiates(params: dict) -> Callable:
    """Checks if the unit initiated combat (Player Phase)."""

    def evaluate(unit: "CombatantState", foe: "CombatantState") -> bool:
        return getattr(unit, "is_initiator", False)

    return evaluate


def _evaluate_foe_initiates(params: dict) -> Callable:
    """Checks if the foe initiated combat (Enemy Phase)."""

    def evaluate(unit: "CombatantState", foe: "CombatantState") -> bool:
        return getattr(foe, "is_initiator", False)

    return evaluate


def _evaluate_spaces_moved(params: dict) -> Callable:
    """Spaces moved. Only the initiator moves into combat, so non-initiator
    movement is always 0 — clash-style skills should use the default."""
    min_spaces = params.get("min_spaces", 1)

    def evaluate(unit: "CombatantState", foe: "CombatantState") -> bool:
        initiator = unit if getattr(unit, "is_initiator", False) else foe
        return getattr(initiator, "spaces_moved", 0) >= min_spaces

    return evaluate


def _evaluate_ally_within_spaces(params: dict) -> Callable:
    """Checks ally-proximity counts supplied on the unit (duel-sim scenario facts).

    params:
      check: which proximity field to read —
             "2_spaces" | "3_spaces" | "3_rows_cols"
      min_allies: how many allies must be within that range (default 1)
      target: "self" | "foe" (default "self")
    """
    check = params.get("check", "2_spaces")
    min_allies = params.get("min_allies", 1)
    target_str = params.get("target", "self")

    field = {
        "1_space": "allies_within_1_space",
        "2_spaces": "allies_within_2_spaces",
        "3_spaces": "allies_within_3_spaces",
        "3_rows_cols": "allies_within_3_rows_cols",
    }[check]  # checks for typos

    def evaluate(unit: "CombatantState", foe: "CombatantState") -> bool:
        target = unit if target_str == "self" else foe
        return getattr(target.unit, field) >= min_allies

    return evaluate


def _evaluate_first_combat_of_turn(params: dict) -> Callable:
    """True if this is the unit's first combat this turn (Divine Nectar, etc.)."""
    target_str = params.get("target", "self")

    def evaluate(unit: "CombatantState", foe: "CombatantState") -> bool:
        target = unit if target_str == "self" else foe
        return getattr(target.unit, "first_combat_of_turn", False)

    return evaluate


def _make_unit_flag_evaluator(attr: str) -> Callable[[dict], Callable]:
    """Factory for conditions that read a boolean the user set on the Unit
    (is_transformed, is_savior, turn_window_active): scenario facts the
    engine doesn't compute, only checks. `target` picks whose flag."""

    def builder(params: dict) -> Callable:
        target_str = params.get("target", "self")

        def evaluate(unit: "CombatantState", foe: "CombatantState") -> bool:
            target = unit if target_str == "self" else foe
            return getattr(target.unit, attr)

        return evaluate

    return builder


_evaluate_is_transformed = _make_unit_flag_evaluator("is_transformed")
_evaluate_savior = _make_unit_flag_evaluator("is_savior")
_evaluate_turn_window = _make_unit_flag_evaluator("turn_window_active")


def _evaluate_user_answer(params: dict) -> Callable:
    """What the user answered to one of the skill's `user_questions`. `answer`
    is filled in when the condition is built, from the unit holding the skill."""
    answer = params["answer"]

    def evaluate(unit: CombatantState, foe: CombatantState) -> bool:
        return answer

    return evaluate


def _evaluate_foe_weapon_type(params: dict) -> Callable:
    """Checks if the foe's weapon matches a specific list."""
    valid_types = params.get("types", [])

    def evaluate(unit: "CombatantState", foe: "CombatantState") -> bool:
        return foe.unit.weapon_type.name in valid_types

    return evaluate


def _evaluate_foe_color(params: dict) -> Callable:
    """Checks if the foe's colour is in a list (the colour-gated half of a
    Feud skill: "if in combat against a blue foe, inflicts -4")."""
    colors = params["colors"]

    def evaluate(unit: "CombatantState", foe: "CombatantState") -> bool:
        return foe.unit.color.name in colors

    return evaluate


def _make_hp_pct_evaluator(
    compare: Callable[[float, float], bool],
) -> Callable[[dict], Callable]:
    """Factory for HP-percentage-threshold conditions. start_hp_* and cbt_hp_*
    share it: both read the current HP, only their timing differs."""

    def builder(params: dict) -> Callable:
        threshold = params.get("threshold", 0)
        target_str = params.get("target", "self")

        def evaluate(unit: "CombatantState", foe: "CombatantState") -> bool:
            target = unit if target_str == "self" else foe
            pct = (target.current_hp / target.unit.max_hp) * 100
            return compare(pct, threshold)

        return evaluate

    return builder


_evaluate_hp_above_pct = _make_hp_pct_evaluator(lambda pct, threshold: pct >= threshold)
_evaluate_hp_below_pct = _make_hp_pct_evaluator(lambda pct, threshold: pct < threshold)


def _evaluate_visible_stat_check(params: dict) -> Callable:
    """Generic visible-stat comparison (Eldhrimnir, etc.), on the stat screen
    with this turn's grants included."""
    stat = params.get("stat", "res")
    margin = params.get("margin", 0)
    comparison = params.get("comparison", "greater_or_equal")

    def evaluate(unit: "CombatantState", foe: "CombatantState") -> bool:
        unit_stat = getattr(unit.visible_stats, stat)
        foe_stat = getattr(foe.visible_stats, stat)
        threshold = foe_stat + margin
        if comparison == "lesser_than":
            return unit_stat < threshold
        return unit_stat >= threshold

    return evaluate


def _evaluate_cbt_stat_check(params: dict) -> Callable:
    """Generic in-combat stat comparison (handles Spd, Def, Res, etc).

    include_phantom defaults to True: most stat checks (Breath of Life's Def
    threshold, the Brave-trigger conditional, etc.) are ordinary stat
    comparisons and should see Phantom Spd/Res/Def like any other bonus.
    Follow-up eligibility and Potent are the deliberate exceptions, and they
    have their own dedicated evaluators (_evaluate_potent_spd_check,
    _evaluate_cbt_stat_sum_check) that never touch Phantom at all — they
    don't go through this function. Pass "include_phantom": false here only
    if a future generic check genuinely needs to ignore Phantom.
    """
    stat = params.get("stat", "spd")
    margin = params.get("margin", 0)
    comparison = params.get("comparison", "greater_or_equal")
    include_phantom = params.get("include_phantom", True)

    def evaluate(unit: "CombatantState", foe: "CombatantState") -> bool:
        if include_phantom:
            unit_stat = unit.cbt_stat_with_phantom(stat)
            foe_stat = foe.cbt_stat_with_phantom(stat)
        else:
            unit_stat = getattr(unit.combat_stats, stat)
            foe_stat = getattr(foe.combat_stats, stat)
        threshold = foe_stat + margin
        if comparison == "lesser_than":
            return unit_stat < threshold
        return unit_stat >= threshold

    return evaluate


def _evaluate_num_bonus_penalty_total(params: dict) -> Callable:
    """Checks total active effects."""
    min_count = params.get("min_count", 1)
    include_foe = params.get("include_foe", False)

    def evaluate(unit: "CombatantState", foe: "CombatantState") -> bool:
        total = unit.bonus_count + unit.penalty_count
        if include_foe:
            total += foe.bonus_count + foe.penalty_count
        return total >= min_count

    return evaluate


def _evaluate_is_engaged(params: dict) -> Callable:
    """Salvaged from Fell Spirit: Checks if either unit is Engaged."""

    def evaluate(unit: "CombatantState", foe: "CombatantState") -> bool:
        return unit.unit.is_engaged or foe.unit.is_engaged

    return evaluate


def _evaluate_triggers_brave(params: dict) -> Callable:
    """Checks if the Brave effect is active"""
    target_str = params.get("target", "self")

    def evaluate(unit, foe) -> bool:
        target = unit if target_str == "self" else foe
        return target.triggers_brave

    return evaluate


def _evaluate_potent_spd_check(params: dict) -> Callable:
    """Standard Potent trigger. A normal follow-up needs spd_diff >= 5; Potent
    lowers that requirement by `spd_lower`, so it triggers when
        (unit_spd - foe_spd) >= 5 - spd_lower.

    Example: Potent 10 (spd_lower=10) triggers at spd_diff >= -5, so a unit 5
    slower than its foe still gets Potent.

    Reads combat_stats.spd directly (not cbt_stat_with_phantom), so Phantom
    Spd is excluded, per its design (see CombatantState.cbt_stat_with_phantom).
    Includes frozen effects (they're part of combat Spd).
    """
    spd_lower = params["spd_lower"]
    base = 5  # the standard natural-follow-up Spd requirement

    def evaluate(unit: "CombatantState", foe: "CombatantState") -> bool:
        spd_diff = unit.combat_stats.spd - foe.combat_stats.spd
        return spd_diff >= base - spd_lower

    return evaluate


def _evaluate_cbt_stat_sum_check(params: dict) -> Callable:
    """Compares a SUM of the unit's in-combat stats vs the foe's, with a margin.
    Used by the Spd+Def Potent: Spd+Def >= foe's Spd+Def + margin.

    This is a Potent-only evaluator (its one documented use is the Spd+Def
    Potent variant), so unlike _evaluate_cbt_stat_check it has no
    include_phantom toggle at all — it must always exclude Phantom, the same
    as _evaluate_potent_spd_check, so there's nothing to accidentally flip.
    """
    stats = params["stats"]  # e.g. ["spd", "defense"]
    margin = params.get("margin", 0)
    comparison = params.get("comparison", "greater_or_equal")

    def evaluate(unit: "CombatantState", foe: "CombatantState") -> bool:
        u = sum(getattr(unit.combat_stats, s) for s in stats)
        f = sum(getattr(foe.combat_stats, s) for s in stats)
        threshold = f + margin
        return u < threshold if comparison == "lesser_than" else u >= threshold

    return evaluate


def _evaluate_potent_patience(params: dict) -> Callable:
    """Patience-type (guaranteed) Potent: triggers whenever the unit's base
    Spd is 30 or higher, regardless of the foe's Spd."""

    def evaluate(unit: "CombatantState", foe: "CombatantState") -> bool:
        return unit.unit.base_stats.spd >= 30

    return evaluate


def _evaluate_style_enabled(params: dict) -> Callable:
    """Checks if unit should use style if possible"""

    def evaluate(unit: "CombatantState", foe: "CombatantState") -> bool:
        return unit.nb_styles == 1 and unit.style_enabled

    return evaluate


# ── registry ─────────────────────────────────────────────────────────────────


CONDITION_REGISTRY: dict[str, tuple[Timing, Callable[[dict], Callable]]] = {
    "user_answer": (Timing.SOT_GRANT, _evaluate_user_answer),
    "unit_initiates": (Timing.STATIC, _evaluate_unit_initiates),
    "foe_initiates": (Timing.STATIC, _evaluate_foe_initiates),
    "spaces_moved": (Timing.STATIC, _evaluate_spaces_moved),
    "ally_within_spaces": (Timing.STATIC, _evaluate_ally_within_spaces),
    "first_combat_of_turn": (Timing.STATIC, _evaluate_first_combat_of_turn),
    "is_transformed": (Timing.STATIC, _evaluate_is_transformed),
    "savior": (Timing.STATIC, _evaluate_savior),
    "turn_window": (Timing.STATIC, _evaluate_turn_window),
    "foe_weapon_type": (Timing.STATIC, _evaluate_foe_weapon_type),
    "foe_color": (Timing.STATIC, _evaluate_foe_color),
    "is_engaged": (Timing.STATIC, _evaluate_is_engaged),
    "style_enabled": (Timing.STATIC, _evaluate_style_enabled),
    "potent_patience": (Timing.STATIC, _evaluate_potent_patience),
    "visible_stat_check": (Timing.STATIC, _evaluate_visible_stat_check),
    "bonus_penalty_total": (Timing.STATIC, _evaluate_num_bonus_penalty_total),
    "start_hp_above_pct": (Timing.POST_AOE, _evaluate_hp_above_pct),
    "start_hp_below_pct": (Timing.POST_AOE, _evaluate_hp_below_pct),
    "cbt_stat_check": (Timing.POST_COMBAT_STATS, _evaluate_cbt_stat_check),
    "cbt_stat_sum_check": (Timing.POST_COMBAT_STATS, _evaluate_cbt_stat_sum_check),
    "potent_spd_check": (Timing.POST_COMBAT_STATS, _evaluate_potent_spd_check),
    "triggers_brave": (Timing.POST_STRIKE_SEQUENCE, _evaluate_triggers_brave),
    "cbt_hp_above_pct": (Timing.EACH_STRIKE, _evaluate_hp_above_pct),
    "cbt_hp_below_pct": (Timing.EACH_STRIKE, _evaluate_hp_below_pct),
}

# ── classes ─────────────────────────────────────────────────────────────────


@dataclass
class AtomicCondition:
    type: str
    params: dict
    timing: Timing
    func: Callable


@dataclass
class AnyOf:
    conditions: list[Condition]


@dataclass
class AllOf:
    conditions: list[Condition]


Condition = AtomicCondition | AnyOf | AllOf


def check_condition(
    cond: Condition,
    timing: Timing,
    unit: CombatantState,
    foe: CombatantState,
) -> bool | None:
    """True or False once decided, None while a later pass is needed. Every
    condition due by `timing` is evaluated, not only this pass's own: STATIC also
    settles the SOT_GRANT conditions of the effects that aren't grants."""
    if isinstance(cond, AtomicCondition):
        if cond.timing > timing:
            return None
        return cond.func(unit, foe)
    if isinstance(cond, AllOf):
        return _check_allof(cond, timing, unit, foe)
    return _check_anyof(cond, timing, unit, foe)


def holds_now(cond: Condition, unit: CombatantState, foe: CombatantState) -> bool:
    """Whether a condition the passes left pending holds at this strike. Unlike
    check_condition it never prunes: the next strike asks again."""
    if isinstance(cond, AtomicCondition):
        return cond.func(unit, foe)
    combine = all if isinstance(cond, AllOf) else any
    return combine(holds_now(c, unit, foe) for c in cond.conditions)


def _check_anyof(
    anyof: AnyOf,
    timing: Timing,
    unit: CombatantState,
    foe: CombatantState,
) -> bool | None:
    # Branches resolve at different timings, so prune as we go: a failed branch
    # is forgotten, a passed one decides, and the node stays pending while any
    # branch is still unevaluated. Mutation is safe because build_effect
    # constructs a fresh condition tree for every simulation.
    pending = []
    for c in anyof.conditions:
        result = check_condition(c, timing, unit, foe)
        if result is True:
            return True
        if result is None:
            pending.append(c)
    anyof.conditions = pending
    return None if pending else False


def _check_allof(
    allof: AllOf,
    timing: Timing,
    unit: CombatantState,
    foe: CombatantState,
) -> bool | None:
    pending = []
    for c in allof.conditions:
        result = check_condition(c, timing, unit, foe)
        if result is False:
            return False
        if result is None:
            pending.append(c)
    allof.conditions = pending
    return None if pending else True


# ── builders ─────────────────────────────────────────────────────────────────


def _build_atomic_condition(data: dict, answers: dict[str, bool]) -> AtomicCondition:
    c_type = data["type"]
    params = data.get("params", {})

    if c_type not in CONDITION_REGISTRY:
        raise ValueError(f"Unknown condition type: {c_type}")

    if c_type == "user_answer":
        key = params.get("key")
        if key not in answers:
            raise ValueError(f"user_answer reads {key!r}, which is not in user_questions")
        params = {**params, "answer": answers[key]}

    timing, func_builder = CONDITION_REGISTRY[c_type]

    return AtomicCondition(
        type=c_type,
        params=params,
        timing=timing,
        func=func_builder(params),
    )


def _build_condition(data: dict, answers: dict[str, bool]) -> Condition:
    if "any_of" in data:
        return AnyOf(conditions=[_build_condition(c, answers) for c in data["any_of"]])
    if "all_of" in data:
        return AllOf(conditions=[_build_condition(c, answers) for c in data["all_of"]])
    return _build_atomic_condition(data, answers)


def build_conditions(
    data_list: list[dict], answers: dict[str, bool] | None = None
) -> list[Condition]:
    """`answers` holds the answer to each of the source skill's questions."""
    return [_build_condition(c, answers or {}) for c in data_list]
