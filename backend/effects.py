from dataclasses import dataclass
from typing import Literal
from .constants import COMBAT_STATS, Color, EffectType, STRIKE_VALUES, FORMULA_NAMES
from .conditions import CONDITION_REGISTRY, Condition, Timing, build_conditions

EFFECT_LIST_MAP: dict[EffectType, str] = {
    # ── AoE ──────────────────────────────────────────────────────────────
    EffectType.TRIGGER_AOE: "effects_AoE",
    EffectType.TRIGGER_AOE_NEUT: "effects_AoE",
    EffectType.FLAT_DAMAGE_AOE: "effects_AoE",
    EffectType.FLAT_DR_AOE: "effects_AoE",
    EffectType.PERC_DR_AOE: "effects_AoE",
    EffectType.HEXBLADE_AOE: "effects_AoE",
    EffectType.HEXBLADE_AOE_NEUT: "effects_AoE",
    EffectType.PULSE_AOE: "effects_AoE",
    # ── Combat stats ─────────────────────────────────────────────────────
    EffectType.STAT_BOOST: "effects_combat_stats",
    EffectType.STAT_DAUNT: "effects_combat_stats",
    EffectType.BONUS_NEUT: "effects_combat_stats",
    EffectType.PENALTY_NEUT: "effects_combat_stats",
    EffectType.FEUD: "effects_combat_stats",
    EffectType.BONUS_DOUBLER: "effects_combat_stats",
    EffectType.PENALTY_DOUBLER: "effects_combat_stats",
    EffectType.FRINGE_BONUS: "effects_combat_stats",
    EffectType.SABOTAGE: "effects_combat_stats",
    EffectType.PHANTOM_STAT: "effects_combat_stats",
    EffectType.RANGE_EXTENSION: "effects_combat_stats",
    # ── Strike sequence ─────────────────────────────────────────────────
    EffectType.FU_DENY: "effects_strike_sequence",
    EffectType.OFF_NFU: "effects_strike_sequence",
    EffectType.DEF_NFU: "effects_strike_sequence",
    EffectType.GFU: "effects_strike_sequence",
    EffectType.BRAVE: "effects_strike_sequence",
    EffectType.POTENT: "effects_strike_sequence",
    EffectType.VANTAGE: "effects_strike_sequence",
    EffectType.VANTAGE_NEUT: "effects_strike_sequence",
    EffectType.DESPERATION: "effects_strike_sequence",
    EffectType.DESPERATION_NEUT: "effects_strike_sequence",
    EffectType.COUNTERATTACK: "effects_strike_sequence",
    EffectType.FLASH: "effects_strike_sequence",
    EffectType.FLASH_NEUT: "effects_strike_sequence",
    EffectType.OFF_FROZEN: "effects_strike_sequence",
    EffectType.DEF_FROZEN: "effects_strike_sequence",
    # ── Start of turn ────────────────────────────────────────────────────
    EffectType.GRANT_VISIBLE_BUFF: "effects_start_of_turn",
    EffectType.INFLICT_VISIBLE_DEBUFF: "effects_start_of_turn",
    EffectType.GRANT_STATUS: "effects_start_of_turn",
    EffectType.GRANT_GREAT_TALENT: "effects_start_of_turn",
    # ── Pre-combat ───────────────────────────────────────────────────────
    EffectType.BURN_DAMAGE: "effects_pre_combat",
    EffectType.BURN_HEAL: "effects_pre_combat",
    # ── On-strike ────────────────────────────────────────────────────────
    EffectType.TWIN: "effects_pre_combat",
    EffectType.DR_PIERCE: "effects_on_strike",
    EffectType.HEXBLADE_STRIKE: "effects_pre_combat",
    EffectType.NEUT_HEXBLADE_STRIKE: "effects_pre_combat",
    EffectType.EFFECTIVE: "effects_on_strike",
    EffectType.NEUT_EFFECTIVE: "effects_on_strike",
    EffectType.SPECIAL_TRIGGER_NEUT: "effects_pre_combat",
    EffectType.FLAT_DR_STRIKE: "effects_on_strike",
    EffectType.PERC_DR_STRIKE: "effects_on_strike",
    EffectType.FLAT_DAMAGE_STRIKE: "effects_on_strike",
    EffectType.REFLEX: "effects_on_strike",
    EffectType.BRIAR: "effects_on_strike",
    EffectType.PULSE_STRIKE: "effects_on_strike",
    EffectType.SCOWL_STRIKE: "effects_on_strike",
    EffectType.HEAL_STRIKE: "effects_on_strike",
    EffectType.OFF_BREATH: "effects_on_strike",
    EffectType.DEF_BREATH: "effects_on_strike",
    EffectType.BREATH_NEUT: "effects_on_strike",
    EffectType.OFF_GUARD: "effects_on_strike",
    EffectType.DEF_GUARD: "effects_on_strike",
    EffectType.GUARD_NEUT: "effects_on_strike",
    EffectType.DR_FLOOR: "effects_on_strike",
    EffectType.DEEP_WOUNDS_IN_CBT: "effects_on_strike",
    EffectType.NEUT_DEEP_WOUNDS_IN_CBT: "effects_on_strike",
    EffectType.REDUCE_DEEP_WOUNDS_IN_CBT: "effects_on_strike",
    EffectType.TRIANGLE_ADEPT: "effects_on_strike",
    EffectType.CANCEL_AFFINITY: "effects_on_strike",
    EffectType.STAFF_FULL_DAMAGE: "effects_on_strike",
    EffectType.MIRACLE: "effects_on_strike",
    EffectType.MIRACLE_NEUT: "effects_on_strike",
    # ── Post-combat ──────────────────────────────────────────────────────
    EffectType.HEAL_POST_CBT: "effects_after_combat",
    EffectType.GRANT_GREAT_TALENT_POST_CBT: "effects_after_combat",
    EffectType.DAMAGE_POST_CBT: "effects_after_combat",
    EffectType.DEEP_WOUNDS_POST_CBT: "effects_after_combat",
    EffectType.NEUT_DEEP_WOUNDS_POST_CBT: "effects_after_combat",
    EffectType.REDUCE_DEEP_WOUNDS_POST_CBT: "effects_after_combat",
}


@dataclass
class Effect:
    type: EffectType
    applied_by: Literal["self", "foe", "ally", "enemy"]
    params: dict
    conditions: list[Condition]
    source_color: Color | None = None  # the ally's colour for ally/enemy effects


# Params the engine reads with [] rather than .get(); missing keys fail here,
# at simulation start, with the effect named, instead of a bare KeyError later.
REQUIRED_PARAMS: dict[EffectType, frozenset[str]] = {
    EffectType.TRIGGER_AOE: frozenset({"coefficient"}),
    EffectType.RANGE_EXTENSION: frozenset({"min", "max"}),
    EffectType.TWIN: frozenset({"value"}),
    EffectType.DR_PIERCE: frozenset({"value"}),
    EffectType.POTENT: frozenset({"damage_pct"}),
    EffectType.PERC_DR_STRIKE: frozenset({"piercable"}),
    EffectType.STAT_BOOST: frozenset({"stats"}),
    EffectType.STAT_DAUNT: frozenset({"stats"}),
    EffectType.PHANTOM_STAT: frozenset({"stats"}),
    EffectType.BONUS_NEUT: frozenset({"stats"}),
    EffectType.PENALTY_NEUT: frozenset({"stats"}),
    EffectType.GRANT_VISIBLE_BUFF: frozenset({"stats"}),
    EffectType.INFLICT_VISIBLE_DEBUFF: frozenset({"stats"}),
    EffectType.GRANT_STATUS: frozenset({"status"}),
    EffectType.GRANT_GREAT_TALENT: frozenset({"stats"}),
    EffectType.GRANT_GREAT_TALENT_POST_CBT: frozenset({"stats"}),
}

# The last condition pass that runs before each list is consumed. A condition
# with a later timing would still be pending when the effect is applied, and
# the engine has no way to honour it then, so such effects are rejected at load.
LATEST_TIMING_BY_LIST: dict[str, Timing] = {
    "effects_start_of_turn": Timing.SOT_GRANT,
    "effects_AoE": Timing.STATIC,
    "effects_combat_stats": Timing.POST_AOE,
    "effects_strike_sequence": Timing.POST_COMBAT_STATS,
    "effects_pre_combat": Timing.POST_STRIKE_SEQUENCE,
    "effects_on_strike": Timing.EACH_STRIKE,
    "effects_after_combat": Timing.POST_STRIKE_SEQUENCE,
}

# Effects read earlier than the rest of their list. Deep Wounds also blocks the
# healing that happens before the first strike.
LATEST_TIMING_OVERRIDES: dict[EffectType, Timing] = {
    EffectType.RANGE_EXTENSION: Timing.STATIC,   # _range_calculation, right after the static pass
    EffectType.DEEP_WOUNDS_IN_CBT: Timing.POST_STRIKE_SEQUENCE,
    EffectType.NEUT_DEEP_WOUNDS_IN_CBT: Timing.POST_STRIKE_SEQUENCE,
    EffectType.REDUCE_DEEP_WOUNDS_IN_CBT: Timing.POST_STRIKE_SEQUENCE,
}


def is_grant(effect_type: str) -> bool:
    """Whether an effect is a start-of-turn grant, applied before any other
    effect is distributed."""
    return EFFECT_LIST_MAP.get(effect_type) == "effects_start_of_turn"


def latest_condition_timing(effect_type: EffectType) -> Timing:
    return LATEST_TIMING_OVERRIDES.get(
        effect_type, LATEST_TIMING_BY_LIST[EFFECT_LIST_MAP[effect_type]]
    )


def atomic_conditions(conditions: list[dict]):
    """Every atomic condition in a condition list, nested ones included."""
    for cond in conditions:
        if "any_of" in cond:
            yield from atomic_conditions(cond["any_of"])
        elif "all_of" in cond:
            yield from atomic_conditions(cond["all_of"])
        else:
            yield cond


def _formula_names(params: dict):
    """Every formula name in a param block, a nested flat block included."""
    yield params.get("formula", "")
    if isinstance(params.get("flat"), dict):
        yield from _formula_names(params["flat"])


def validate_effect_desc(desc: dict) -> list[str]:
    """Returns every problem with a raw effect dict, empty if it is well-formed.
    Shared by build_effect (raises) and the data-integrity tests (reports)."""
    problems = []
    try:
        effect_type = EffectType(desc.get("effect"))
    except ValueError:
        return [f"unknown effect type {desc.get('effect')!r}"]
    if effect_type not in EFFECT_LIST_MAP:
        problems.append(f"{effect_type.value} has no EFFECT_LIST_MAP entry")
    else:
        limit = latest_condition_timing(effect_type)
        types = {c.get("type") for c in atomic_conditions(desc.get("conditions", []))}
        too_late = sorted({
            CONDITION_REGISTRY[t][0] for t in types
            if t in CONDITION_REGISTRY and CONDITION_REGISTRY[t][0] > limit
        })
        if too_late:
            problems.append(
                f"{effect_type.value} is applied right after the {limit.name} pass, "
                f"so it cannot be gated on {[t.name for t in too_late]} conditions"
            )
    if desc.get("target") not in ("self", "foe", "ally", "enemy"):
        problems.append(f"target must be 'self', 'foe', 'ally' or 'enemy', got {desc.get('target')!r}")
    params = desc.get("params", {})
    missing = REQUIRED_PARAMS.get(effect_type, frozenset()) - params.keys()
    if missing:
        problems.append(f"{effect_type.value} missing params {sorted(missing)}")
    if "strike" in params and params["strike"] not in STRIKE_VALUES:
        problems.append(f"unknown strike value {params['strike']!r}")
    formulas = list(_formula_names(params))
    for name in formulas:
        if name not in FORMULA_NAMES:
            problems.append(f"unknown formula {name!r}")
    if "burn_taken" in formulas and effect_type is not EffectType.BURN_HEAL:
        problems.append(
            "burn_taken is only known once burn has landed, "
            "so only BURN_HEAL can read it"
        )
    magnitude_types = {EffectType.GRANT_VISIBLE_BUFF, EffectType.INFLICT_VISIBLE_DEBUFF}
    great_talent_types = {EffectType.GRANT_GREAT_TALENT, EffectType.GRANT_GREAT_TALENT_POST_CBT}
    if effect_type in magnitude_types | great_talent_types:
        negative = {k: v for k, v in params.get("stats", {}).items() if v < 0}
        if negative:
            problems.append(
                f"{effect_type.value} stats are magnitudes and must be >= 0, got {negative}"
            )
    if effect_type in great_talent_types:
        unknown = sorted(set(params.get("stats", {})) - set(COMBAT_STATS))
        if unknown:
            problems.append(f"{effect_type.value} stats must be among {COMBAT_STATS}, got {unknown}")
    if effect_type is EffectType.FEUD:
        unknown = [c for c in params.get("colors", []) if c not in Color.__members__]
        if unknown:
            problems.append(f"FEUD colors must be Color names, got {unknown}")
    if effect_type is EffectType.BRIAR and "flat" not in params and not params.get("formula"):
        problems.append("BRIAR needs a percent: 'flat' or a 'formula'")
    return problems


def build_effect(
    desc: dict,
    applied_by: str,
    source_color: Color | None = None,
    answers: dict[str, bool] | None = None,
) -> Effect:
    problems = validate_effect_desc(desc)
    if problems:
        raise ValueError(
            f"Malformed effect {desc.get('effect')!r}: " + "; ".join(problems)
        )
    return Effect(
        type=EffectType(desc["effect"]),
        applied_by=applied_by,
        params=desc.get("params", {}),
        conditions=build_conditions(desc.get("conditions", []), answers),
        source_color=source_color,
    )
