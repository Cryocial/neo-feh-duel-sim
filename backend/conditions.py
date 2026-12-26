from __future__ import annotations
from dataclasses import dataclass
from typing import Callable, Literal, TYPE_CHECKING

# prevents circular imports with combatcalculator.py
if TYPE_CHECKING:
    from .combatcalculator import CombatantState

Timing = Literal[
    "static", "post_aoe", "post_combat_stats", "post_strike_sequence", "post_combat"
]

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


def _evaluate_foe_weapon_type(params: dict) -> Callable:
    """Checks if the foe's weapon matches a specific list."""
    valid_types = params.get("types", [])

    def evaluate(unit: "CombatantState", foe: "CombatantState") -> bool:
        return foe.unit.weapon_type.name in valid_types

    return evaluate


def _evaluate_foe_movement_type(params: dict) -> Callable:
    """Checks if the foe's movement type is in a list."""
    valid_types = params["types"]

    def evaluate(unit: "CombatantState", foe: "CombatantState") -> bool:
        return foe.unit.movement_type.name in valid_types

    return evaluate


def _evaluate_special_type(params: dict) -> Callable:
    """Checks the equipped Special's type. "If unit's attack can trigger unit's
    Special" is types ["OFF"]; an area-of-effect Special is ["AOE"]."""
    valid_types = params["types"]
    target_str = params.get("target", "self")

    def evaluate(unit: "CombatantState", foe: "CombatantState") -> bool:
        target = unit if target_str == "self" else foe
        return target.special_type.name in valid_types

    return evaluate


def _evaluate_special_accelerated(params: dict) -> Callable:
    """Checks if the unit's maximum Special cooldown is reduced ("Special
    trigger is accelerated"), which some skills treat like "attacks twice"."""
    target_str = params.get("target", "self")

    def evaluate(unit: "CombatantState", foe: "CombatantState") -> bool:
        target = unit if target_str == "self" else foe
        special = target.unit.special
        return special is not None and target.unit.max_cooldown < special.cooldown

    return evaluate


def _evaluate_has_status(params: dict) -> Callable:
    """Checks if a named status is active, granted this turn or brought in."""
    name = params["status"]
    target_str = params.get("target", "self")

    def evaluate(unit: "CombatantState", foe: "CombatantState") -> bool:
        target = unit if target_str == "self" else foe
        return any(s.name == name for s in target.statuses)

    return evaluate


_COLOR_BEATS = {"RED": "GREEN", "GREEN": "BLUE", "BLUE": "RED"}


def _evaluate_weapon_triangle(params: dict) -> Callable:
    """Checks the colour match-up: state is "advantage", "disadvantage" or
    "both_colorless". Reads the units' own colours only."""
    state = params["state"]
    if state not in ("advantage", "disadvantage", "both_colorless"):
        raise ValueError(f"Unknown weapon_triangle state: {state!r}")

    def evaluate(unit: "CombatantState", foe: "CombatantState") -> bool:
        own, other = unit.unit.color.name, foe.unit.color.name
        if state == "both_colorless":
            return own == other == "COLORLESS"
        if state == "disadvantage":
            own, other = other, own
        return _COLOR_BEATS.get(own) == other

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
    """Factory for HP-percentage-threshold conditions (hp_above_pct / hp_below_pct)."""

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
    """Generic visible-stat comparison (Ploy, Eldhrimnir, etc.).

    Used by start-of-turn grants, which are evaluated eagerly outside the
    timing system (see CombatEngine._start_of_turn_conditions_pass, which
    calls cond.func directly). Reads CombatantState.visible_stats, which
    _initialize fills before any start-of-turn grant lands and again after,
    so a start-of-turn check sees none of them and a check during combat sees
    them all.
    """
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


def _evaluate_status_count(params: dict) -> Callable:
    """Counts one kind of status on one side: "if Penalty effects are active
    on foe" is kind "penalty", target "foe". Stat bonuses and penalties don't
    count, as in bonus_penalty_total."""
    kind = params["kind"]
    if kind not in ("bonus", "penalty"):
        raise ValueError(f"Unknown status_count kind: {kind!r}")
    min_count = params.get("min_count", 1)
    target_str = params.get("target", "self")

    def evaluate(unit: "CombatantState", foe: "CombatantState") -> bool:
        target = unit if target_str == "self" else foe
        return getattr(target, f"{kind}_count") >= min_count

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


def _evaluate_unit_attacked(params: dict) -> Callable:
    """Checks if the unit struck at least once this combat ("if unit
    attacked"). It doesn't need to initiate, deal damage or survive."""

    def evaluate(unit: "CombatantState", foe: "CombatantState") -> bool:
        return unit.strike_count > 0

    return evaluate


def _evaluate_special_triggered(params: dict) -> Callable:
    """Checks if the unit's Special triggered this combat, area-of-effect included."""

    def evaluate(unit: "CombatantState", foe: "CombatantState") -> bool:
        return unit.special_use_count > 0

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
    "unit_initiates": ("static", _evaluate_unit_initiates),
    "foe_initiates": ("static", _evaluate_foe_initiates),
    "spaces_moved": ("static", _evaluate_spaces_moved),
    "ally_within_spaces": ("static", _evaluate_ally_within_spaces),
    "first_combat_of_turn": ("static", _evaluate_first_combat_of_turn),
    "is_transformed": ("static", _evaluate_is_transformed),
    "savior": ("static", _evaluate_savior),
    "turn_window": ("static", _evaluate_turn_window),
    "foe_weapon_type": ("static", _evaluate_foe_weapon_type),
    "foe_color": ("static", _evaluate_foe_color),
    "foe_movement_type": ("static", _evaluate_foe_movement_type),
    "status_count": ("static", _evaluate_status_count),
    "special_type": ("static", _evaluate_special_type),
    "special_accelerated": ("static", _evaluate_special_accelerated),
    "has_status": ("static", _evaluate_has_status),
    "weapon_triangle": ("static", _evaluate_weapon_triangle),
    "is_engaged": ("static", _evaluate_is_engaged),
    "style_enabled": ("static", _evaluate_style_enabled),
    "potent_patience": ("static", _evaluate_potent_patience),
    "visible_stat_check": ("static", _evaluate_visible_stat_check),
    "bonus_penalty_total": ("static", _evaluate_num_bonus_penalty_total),
    "hp_above_pct": ("post_aoe", _evaluate_hp_above_pct),
    "hp_below_pct": ("post_aoe", _evaluate_hp_below_pct),
    "cbt_stat_check": ("post_combat_stats", _evaluate_cbt_stat_check),
    "cbt_stat_sum_check": ("post_combat_stats", _evaluate_cbt_stat_sum_check),
    "potent_spd_check": ("post_combat_stats", _evaluate_potent_spd_check),
    "triggers_brave": ("post_strike_sequence", _evaluate_triggers_brave),
    "unit_attacked": ("post_combat", _evaluate_unit_attacked),
    "special_triggered": ("post_combat", _evaluate_special_triggered),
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


@dataclass
class Not:
    condition: Condition


Condition = AtomicCondition | AnyOf | AllOf | Not


def check_condition(
    cond: Condition,
    timing: Timing,
    unit: CombatantState,
    foe: CombatantState,
) -> bool | None:
    if isinstance(cond, AtomicCondition):
        if cond.timing != timing:
            return None
        return cond.func(unit, foe)
    if isinstance(cond, AllOf):
        return _check_allof(cond, timing, unit, foe)
    if isinstance(cond, Not):
        result = check_condition(cond.condition, timing, unit, foe)
        return None if result is None else not result
    return _check_anyof(cond, timing, unit, foe)


def evaluate_now(cond: Condition, unit: CombatantState, foe: CombatantState) -> bool:
    """Evaluates a whole condition tree at once, ignoring timings. For
    start-of-turn grants, which resolve before the timed passes begin."""
    if isinstance(cond, AtomicCondition):
        return cond.func(unit, foe)
    if isinstance(cond, Not):
        return not evaluate_now(cond.condition, unit, foe)
    results = (evaluate_now(c, unit, foe) for c in cond.conditions)
    return all(results) if isinstance(cond, AllOf) else any(results)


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


def _bind_to_giver(
    c_type: str, timing: Timing, func: Callable, giver: CombatantState | None
) -> Callable:
    """Makes a condition read the ally giving the effect as "unit", in place of
    the unit it supports: "if foe's Res < unit's Res" on a Drive or a Crux."""
    if giver is None:
        raise ValueError(f"{c_type} checks the giver, but no ally gives this effect")
    if timing not in ("static", "post_aoe"):
        raise ValueError(f"{c_type} can't check the giver: it isn't in this combat")
    return lambda unit, foe: func(giver, foe)


def _build_atomic_condition(data: dict, giver: CombatantState | None) -> AtomicCondition:
    c_type = data["type"]
    params = data.get("params", {})

    if c_type not in CONDITION_REGISTRY:
        raise ValueError(f"Unknown condition type: {c_type}")

    timing, func_builder = CONDITION_REGISTRY[c_type]
    func = func_builder(params)
    if data.get("unit") == "giver":
        func = _bind_to_giver(c_type, timing, func, giver)

    return AtomicCondition(type=c_type, params=params, timing=timing, func=func)


def _build_condition(data: dict, giver: CombatantState | None) -> Condition:
    if "any_of" in data:
        return AnyOf(conditions=[_build_condition(c, giver) for c in data["any_of"]])
    if "all_of" in data:
        return AllOf(conditions=[_build_condition(c, giver) for c in data["all_of"]])
    if "not" in data:
        return Not(condition=_build_condition(data["not"], giver))
    return _build_atomic_condition(data, giver)


def build_conditions(
    data_list: list[dict], giver: CombatantState | None = None
) -> list[Condition]:
    return [_build_condition(c, giver) for c in data_list]
