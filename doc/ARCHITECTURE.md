# Architecture Documentation — FEH Combat Simulator

## Table of Contents
1. [Overview](#overview)
2. [Startup Loading](#startup-loading)
3. [Core Classes](#core-classes)
4. [Condition System](#condition-system)
5. [JSON Parsing](#json-parsing)
6. [User Flow](#user-flow)
7. [Simulation Timeline](#simulation-timeline)

---

## Overview

```
JSON (skills, statuses, units)
        │
        │  read at startup
        ▼
In-memory databases: SKILL_DATABASE, BONUS_DATABASE, PENALTY_DATABASE, UNIT_DATABASE
        │
        │  user builds teams
        ▼
Unit instances (with Skill in each slot, Status in active_statuses)
        │
        │  simulation start
        ▼
CombatantState (with 7 lists of Effect instances created from Skills and Statuses)
        │
        │  step-by-step simulation
        ▼
Result: final HP of both units
```

---

## Startup Loading

At application startup, three JSON files are read and stored in memory:

```python
SKILL_DATABASE:    dict[str, Skill]    # indexed by skill name
BONUS_DATABASE:    dict[str, Status]   # bonus-type statuses, indexed by name
PENALTY_DATABASE:  dict[str, Status]   # penalty-type statuses, indexed by name
UNIT_DATABASE:     dict[str, dict]     # raw data, indexed by unit name
```

`BONUS_DATABASE` and `PENALTY_DATABASE` are both fed from a single status JSON file, with entries routed according to their `type` field.

`Skill` and `Status` are instantiated at startup because they are fully defined by the JSON, with no user input. They are declared `frozen=True` to prevent accidental mutation.

`Unit` is not instantiated at startup because a unit requires user choices (IVs, merges, dragonflowers, etc.) that are not known in advance. `UNIT_DATABASE` only holds raw data (base stats, movement type, color, etc.). If we used a database of `Unit` instances and the user wanted to pit the same unit against itself with different merge counts, we would inevitably need two `Unit` instances, which would force us to copy the object stored in the database — not a clean design.

If two units equip the same skill, they share a reference to the same `Skill` object in memory. This is safe because `Skill` is immutable — it is never modified, only read.

---

## Core Classes

### `Effect` and `EffectType`

An `Effect` represents an atomic behavior applied to one of the two units during combat: stat boost, damage reduction, follow-up neutralization, bonus damage, etc. Each skill or status can carry multiple effects. An `EffectType` is an enum that identifies the nature of the effect and determines how the simulator will interpret it.

In the skill and status JSON files, each effect is encoded as a dictionary that ALWAYS contains the following keys:

- `"effect"` to describe the effect type
- `"target"` : `"self"`, `"foe"`, `"ally"` (the allies of the skill's holder) or `"enemy"` (the foe those allies are fighting). Used **only during construction** of `Effect` objects at simulation startup: it indicates which unit's `CombatantState` should receive the effect. Once distributed, `"target"` is no longer retained — it is not a field of the `Effect` class. (For example, if conditions are met, both the "Foe cannot make a follow-up attack" effect and the "Lancebreaker 3" skill distribute the `EffectType.FU_DENY` effect into the foe's `CombatantState`, while "Windsweep 3" distributes it into the unit's own `CombatantState`.)
- `"range"` (optional, `"ally"` / `"enemy"` effects only): how far the skill reaches, measured from the ally with the skill to the effect's target: the supported unit for `"ally"`, its foe for `"enemy"`. `{"spaces": 3}` is "within 3 spaces of unit", `{"rows_cols": 3}` is "within 3 rows or 3 columns centered on unit", both keys together mean both must hold, and no `"range"` is "on the map". It reads `Unit.position`, a `(column, row)` pair; if either unit isn't placed, the support counts as in range. Add `"to": "enemy"` when an effect on the ally depends on where the foe stands, as in "for foes within 3 rows or 3 columns centered on unit, reduces the percentage of foe's damage reduction by 50%" (a `DR_PIERCE` on the ally), and `"to": "ally"` for the opposite.
- `"params"` are parameters specific to the effect type. For example, an `EffectType.PENALTY_NEUT` effect only lists the stats it neutralizes, `params = { "stats": ["atk", "defense"] }`. An effect like `EffectType.PERC_DR_STRIKE`, however, must specify the reduction percentage and which strikes it applies to. If the effect comes from "Remote Sparrow" then `params = { "formula": "", "multiplier": 0, "flat": 30, "min": 30, "max": 30, "strike": "every_strike", "piercable": True }`, but if it comes from "Guard Echo" then `params = { "formula": "", "multiplier": 0, "flat": 20, "min": 20, "max": 20, "strike": "every_strike", "piercable": True }`
- `"conditions"` describes the activation conditions for the effect (see the [Condition System](#condition-system) section)

At simulation start, the `effects` lists of the equipped `Skill` and `Status` objects are iterated and each dictionary is transformed into an `Effect` instance:

```python
@dataclass
class Effect:
    type:         EffectType
    applied_by:   Literal["self", "foe", "ally", "enemy"]
    params:       dict
    conditions:   list[Condition]
    source_color: Color | None = None
```

`applied_by` tracks the **source** of the effect, not its target: `"self"` if it comes from the holder's own skills or statuses, `"foe"` from the opponent's, `"ally"` from a skill one of the holder's allies has equipped, `"enemy"` from a skill one of the opponent's allies has equipped. Conditions and formulas are always evaluated from the source's point of view (`_owner_and_opponent`), so a `"foe"` or `"enemy"` effect sitting in a unit's list still reads "unit" as the side that produced it.

Allies reach a unit in two ways. `Unit.allies` holds customized support units: only the effects of their skills marked `target: "ally"` (onto the supported unit, as `"ally"`) or `target: "enemy"` (onto its opponent, as `"enemy"`) are distributed, tagged with the ally's colour in `source_color`; their `"self"` / `"foe"` effects stay with the ally, and a unit's own `"ally"` / `"enemy"` effects are ignored in its own combat. `Unit.ally_effects` holds preset supports picked from the UI: `Effect`s already built with `applied_by` `"ally"` or `"enemy"` and an optional `source_color`, copied into the lists at each combat. `source_color` is what `FEUD`'s "disables skills of all blue foes" clause filters on.

---

### `Skill`

```python
@dataclass(frozen=True)
class Skill:
    name:                    str
    slot:                    str
    might:                   int                    # base weapon damage (contributes to visible ATK)
    slaying:                 int                    # visible cooldown reduction in the build
    cooldown:                int
    visible_stats:           StatBlock              # visible bonuses on the stats screen
    effects:                 list[dict]             # raw effect definitions from the JSON
    allowed_movement_types:  list[MovementType]     # empty list = no restriction
    allowed_weapon_types:    list[WeaponType]       # empty list = no restriction
    is_arcane:               bool = False           # bypasses prf restrictions
    is_prf:                  bool = False           # only certain units can equip it
    grants_style:            bool = False           # skill grants a combat Style
    special_type:            SpecialType = SpecialType.NONE   # AOE / OFF / DEF / OTHER, NONE for non-Specials
```

**JSON encoding example for a skill:**

*Arcane Cake:*
>Might 16 Rng 1\
>Accelerates Special trigger (cooldown count-1).
>
>[...]
>
>Grants Atk/Spd/Def/Res+15 to unit, unit deals +25 damage (excluding area-of-effect Specials), reduces damage from foe's attacks by 15 (excluding area-of-effect Specials), reduces damage from foe's Specials by an additional 15 (excluding area-of-effect Specials), and reduces the percentage of foe's non-Special "reduce damage by X%" skills by 50% during combat (excluding area-of-effect Specials).

```json
"Arcane Cake": {
  "type": "weapon",
  "visible": {
    "might": 16,
    "range": 1,
    "slaying": 1,
    "grants": {}
  },
  "allowed_movement_types": [],
  "allowed_weapon_types": ["AXE"],
  "is_arcane": true,
  "is_prf": false,
  "effects": [
    { "effect": "STAT_BOOST",
      "target": "self",
      "params": {
        "stats": ["atk", "spd", "defense", "res"],
        "formula": "",
        "multiplier": 0,
        "flat": 15,
        "min": 15,
        "max": 15
      },
      "conditions": []
    },
    { "effect": "FLAT_DAMAGE_STRIKE",
      "target": "self",
      "params": {
        "formula": "",
        "multiplier": 0,
        "flat": 25,
        "min": 25,
        "max": 25,
        "strike": "every_strike"
      },
      "conditions": []
    },
    { "effect": "FLAT_DR_STRIKE",
      "target": "self",
      "params": {
        "formula": "",
        "multiplier": 0,
        "flat": 15,
        "min": 15,
        "max": 15,
        "strike": "every_strike"
      },
      "conditions": []
    },
    { "effect": "FLAT_DR_STRIKE",
      "target": "self",
      "params": {
        "formula": "",
        "multiplier": 0,
        "flat": 15,
        "min": 15,
        "max": 15,
        "strike": "on_special"
      },
      "conditions": []
    },
    { "effect": "DR_PIERCE",
      "target": "self",
      "params": {
        "value": 50,
        "strike": "every_strike"
      },
      "conditions": []
    }
  ]
}
```

*Nightmare Staff:*
>Might 14 Rng 2\
>Accelerates Special trigger (cooldown count-1).
>
>[...]
>
>At start of combat, if unit's HP ≥ 25%, grants bonus to unit's Atk/Spd/Def/Res = number of foes within 3 rows or 3 columns centered on unit × 3, + 5 (max 14), grants bonus to unit's Atk = max Special cooldown count value × 4, and reduces damage from foe's attacks by 20% of unit's Spd during combat (excluding area-of-effect Specials), and also, if unit's Spd > foe's Spd, foe cannot trigger Specials during combat (excluding area-of-effect Specials).

```json
"Nightmare Staff": {
  "type": "weapon",
  "visible": {
    "might": 14,
    "range": 2,
    "slaying": 1,
    "grants": {}
  },
  "allowed_movement_types": [],
  "allowed_weapon_types": ["COLORLESS_TOME"],
  "is_arcane": false,
  "is_prf": true,
  "effects": [
    {
      "effect": "STAT_BOOST",
      "target": "self",
      "params": {
        "stats": ["atk", "spd", "defense", "res"],
        "formula": "3R3C_foes",
        "multiplier": 3,
        "flat": 5,
        "min": 5,
        "max": 14,
        "unit": "self"
      },
      "conditions": [
        {
          "type": "hp_above_pct", 
          "params": {
            "unit": "self",
            "threshold": 25
          }
        }
      ]
    },
    {
      "effect": "STAT_BOOST",
      "target": "self",
      "params": {
        "stats": ["atk"],
        "formula": "max_cooldown",
        "multiplier": 4,
        "flat": 0,
        "min": 0,
        "max": -1,
        "unit": "self"
      },
      "conditions": [
        {
          "type": "hp_above_pct", 
          "params": {
            "unit": "self",
            "threshold": 25
          }
        }
      ]
    },
    {
      "effect": "FLAT_DR_STRIKE",
      "target": "self",
      "params": {
        "formula": "cbt_stat",
        "multiplier": 0.20,
        "flat": 0,
        "min": 0,
        "max": -1,
        "unit": "self",
        "stat": "spd",
        "strike": "every_strike"
      },
      "conditions": [
        {
          "type": "hp_above_pct", 
          "params": {
            "unit": "self",
            "threshold": 25
          }
        }
      ]
    },
    {
      "effect": "SPECIAL_TRIGGER_NEUT",
      "target": "foe",
      "params": {
        "off": true,
        "def": true
      },
      "conditions": [
        {
          "type": "hp_above_pct", 
          "params": {
            "unit": "self",
            "threshold": 25
          }
        },
        { 
          "type": "cbt_stat_check",
          "params": {
            "stat": "spd",
            "margin": 0
          }
        }
      ]
    }
  ]
}
```

---

### `Status`

```python
@dataclass(frozen=True)
class Status:
    name:         str
    type:         Literal["bonus", "penalty"]
    effects:      list[dict]     # raw effect definitions from the JSON
    grants_style: bool = False   # status grants a combat Style
```

**JSON encoding example for a status:**

*Change of Fate:*
>Grants Atk/Spd/Def/Res+5 to unit and unit deals damage = 3 × the total of the number of Bonus and Penalty effects active on unit, excluding stat bonuses and stat penalties, during combat (max 15; including area-of-effect Specials).

```json
"Change of Fate": {
  "type": "bonus",
  "effects": [
    { "effect": "STAT_BOOST",
      "target": "self",
      "params": {
        "stats": ["atk", "spd", "defense", "res"],
        "formula": "",
        "multiplier": 0,
        "flat": 5,
        "min": 5,
        "max": 5
      },
      "conditions": []
    },
    { "effect": "FLAT_DAMAGE_AOE",
      "target": "self",
      "params": {
        "formula": "num_bonus_and_penalties",
        "multiplier": 3,
        "flat": 0,
        "min": 0,
        "max": 15,
        "unit": "self"
      },
      "conditions": []
    },
    { "effect": "FLAT_DAMAGE_STRIKE",
      "target": "self",
      "params": {
        "formula": "num_bonus_and_penalties",
        "multiplier": 3,
        "flat": 0,
        "min": 0,
        "max": 15,
        "unit": "self",
        "strike": "every_strike"
      },
      "conditions": []
    }
  ]
}
```

---

### `Unit`

Created from `UNIT_DATABASE` data and user choices. Contains only build information. Combat-specific information is stored in `CombatantState`.

```python
class Unit:
    name:             str
    movement_type:    MovementType
    weapon_type:      WeaponType
    color:            Color
    base_stats:       StatBlock
    dragonflower:     int
    merges:           int
    great_talent:     StatBlock   # accumulated over the game, entered per stat like dragonflowers
    ally_bonuses_within_2_spaces:   StatBlock   # highest bonus per stat among allies within 2 (Fringe Bonus)
    ally_penalties_within_2_spaces: StatBlock   # highest penalty per stat among allies within 2 (Sabotage)
    boon:             str | None
    bane:             str | None
    floret:           str | None
    superboon:        list[str]
    superbane:        list[str]
    weapon:           Skill | None
    special:          Skill | None
    a_slot:           Skill | None
    b_slot:           Skill | None
    c_slot:           Skill | None
    s_slot:           Skill | None
    x_slot:           Skill | None
    prf_skills:       list[str]      # names of prf skills equippable by this unit (from UNIT_DATABASE)
    active_statuses:  list[Status]
    visible_buffs:    StatBlock
    visible_debuffs:  StatBlock
    max_cooldown:     int           # computed from the equipped Special and slaying effects
    pre_charge:       int           # cooldown reduction chosen by the user before combat
```

---

### `CombatantState`

At the start of a combat simulation, two `CombatantState` instances are created. They hold the current combat state of a unit with information that evolves throughout it. This includes current HP, the Special cooldown, and the 7 effect lists that drive the simulation.

```python
@dataclass
class CombatantState:
    unit:                    Unit
    current_hp:              int
    current_cooldown:        int                        # initialized to max_cooldown - pre_charge
    combat_stats:            StatBlock | None = None
    defensive_stat:          Literal["defense", "res"] | None = None
    burn_taken:              int = 0                   # HP that BURN_DAMAGE actually took this combat (burn_taken formula)
    reflect_bucket: int = 0                            # damage REFLEX / BRIAR add to the unit's next strike
    bonus_count:             int = 0                   # number of bonus statuses (visible buffs don't count)
    penalty_count:           int = 0                   # number of penalty statuses (visible debuffs don't count)
    special_use_count:       int = 0                   # times the Special was used this combat
    strike_count:            int = 0                   # times the unit has struck this combat
    has_entered_combat:      bool = False              # whether the unit already entered combat this turn
    is_initiator:            bool = False              # whether this unit initiated combat
    triggers_brave:          bool = False              # set during strike-sequence determination; read by triggers_brave condition
    spaces_moved:            int = 0                   # spaces moved before combat (clash conditions)
    visible_buffs:           StatBlock                 # the Unit's visible buffs merged with start-of-turn grants, highest per stat
    visible_debuffs:         StatBlock                 # same for debuffs
    visible_stats:           StatBlock = field(default_factory=StatBlock)  # the stat screen (base + Great Talent + skill stats + weapon Might + visible buffs - debuffs, capped at 99); filled by _initialize before and after the start-of-turn grants
    visible_buffs_eff:       StatBlock | None = None   # visible_buffs minus the stats a BONUS_NEUT on the unit neutralizes; set in _combat_stat_calculations
    visible_debuffs_eff:     StatBlock | None = None   # visible_debuffs minus the stats the unit's PENALTY_NEUT neutralizes
    granted_statuses:        list[Status] = field(default_factory=list)  # statuses granted at start of turn; the `statuses` property adds the Unit's active_statuses
    effects_start_of_turn:   list[Effect] = field(default_factory=list)
    effects_AoE:             list[Effect] = field(default_factory=list)
    effects_combat_stats:    list[Effect] = field(default_factory=list)
    effects_strike_sequence: list[Effect] = field(default_factory=list)
    effects_pre_combat:      list[Effect] = field(default_factory=list)
    effects_on_strike:       list[Effect] = field(default_factory=list)
    effects_after_combat:    list[Effect] = field(default_factory=list)
```
`effects_start_of_turn` : for effects that grant visible stats or statuses at the start of the turn, i.e. of type `EffectType.GRANT_VISIBLE_BUFF`, `EffectType.INFLICT_VISIBLE_DEBUFF` and `EffectType.GRANT_STATUS`.
`effects_AoE` : for effects related to AoE, for example effects of type `EffectType.TRIGGER_AOE`, `EffectType.HEXBLADE_AOE`, `EffectType.PULSE_AOE`, `EffectType.FLAT_DR_AOE`, etc.

`effects_combat_stats` : for effects that impact in-combat stats, i.e. of type `EffectType.STAT_BOOST` and `EffectType.STAT_DAUNT`.

`effects_strike_sequence` : for effects used to determine the strike sequence, for example effects of type `EffectType.FLASH`, `EffectType.GFU`, `EffectType.POTENT`, `EffectType.BRAVE`, `EffectType.VANTAGE`, `EffectType.DESPERATION_NEUT`, etc.

`effects_pre_combat` : for burn damage and start-of-combat healing, i.e. of type `EffectType.BURN_DAMAGE` and `EffectType.BURN_HEAL`.

`effects_on_strike` : for per-strike effects, for example effects of type `EffectType.FLAT_DR_STRIKE`, `EffectType.PERC_DR_STRIKE`, `EffectType.FLAT_DAMAGE_STRIKE`, `EffectType.PULSE_STRIKE`, `EffectType.SCOWL_STRIKE`, `EffectType.HEAL_STRIKE`, `EffectType.OFF_BREATH`, `EffectType.GUARD_NEUT`, etc.

`effects_after_combat` : for post-combat effects, for example effects of type `EffectType.HEAL_POST_CBT`, `EffectType.DAMAGE_POST_CBT`.

---

## Condition System

A condition is a tree made up of two node types:

```python
Timing = Literal["static", "post_aoe", "post_combat_stats", "post_strike_sequence", "post_combat"]

@dataclass
class AtomicCondition:
    type:   str       # "ally_within_spaces", "unit_initiates", "hp_above_pct", "triggers_brave"...
    params: dict      # {"min_allies": 1, "spaces": 3}, {"threshold": 25}, {}...
    timing: Timing    # deduced from the type at startup via CONDITION_REGISTRY, not stored in JSON
    func:   Callable  # (unit: CombatantState, foe: CombatantState) -> bool

@dataclass
class AnyOf:
    conditions: list[Condition]

@dataclass
class AllOf:
    conditions: list[Condition]

Condition = AtomicCondition | AnyOf | AllOf
```

A **timing** is not a moment of the combat: it is the point at which a set of
data becomes final. Each one is named after the step whose completion makes it
so, which is why four of the five carry a `post_` prefix.

The rule that follows is the one thing to remember when adding a condition:

> a condition's timing must be resolved **strictly before** the list holding its
> effect is consumed.

`_evaluate_conditions` is a filter — it removes effects whose condition is
false, it does not undo anything. An effect consumed before its condition is
evaluated is applied unchecked, and removing it afterwards deletes the
instruction, not its consequence.

**`static`** : evaluated before anything runs. Covers everything the engine
never computes — user input, map context, visible stats, bonus and penalty
counts, base stats, weapon type and range, equipped Special, combat style,
initiation, spaces moved, Savior, transformation.

**`post_aoe`** : evaluated once `_resolve_aoe` is done. Covers HP percentages,
which AoE damage can change, and whether an AoE fired.

**`post_combat_stats`** : evaluated once `_combat_stat_calculations` is done.
Covers comparisons of in-combat stats.

**`post_strike_sequence`** : evaluated once `_determine_strike_sequence` is
done. Covers conditions depending on the resolved sequence, for example whether
the foe triggers the "attacks twice" effect.

**`post_combat`** : evaluated once the strike loop in `_resolve_combat` is done,
so only `effects_after_combat` can be gated on it. Covers what actually
happened in combat, which the planned sequence can't tell: whether the unit
attacked ("if unit attacked") reads `strike_count`, since a unit killed before
its turn never strikes.

For an `Effect` `example`, `example.conditions` is a `list[Condition]`. The list is an implicit **AND** at the root level.

**JSON encoding of conditions:**
- A flat array is an implicit AND
- `{ "any_of": [...] }` for OR
- `{ "all_of": [...] }` for an explicit AND (useful nested inside an `any_of`)
- Nodes are recursive and can be nested

An effect from an ally's skill checks its conditions on the unit it supports: a Spd-based Drive compares the supported unit's Spd. When the skill text means the ally itself ("if foe's Res < unit's Res"), the condition carries `"unit": "giver"`: `{ "type": "visible_stat_check", "unit": "giver", "params": {"stat": "res", "margin": 1} }`. The giver isn't in combat, so only `static` and `post_aoe` conditions can check it.

**Logical encoding example:**
- `(A or B or C) and (D or E) and G` → `[AnyOf([A, B, C]), AnyOf([D, E]), G]`

**Compiled at startup:** for each `AtomicCondition`, the condition type is used to:
1. Deduce the `timing` via `CONDITION_REGISTRY[type][0]`
2. Retrieve the evaluation function via `CONDITION_REGISTRY[type][1]` and call it with `params` to produce `func`

**Evaluator:** at each timing, for each effect, the evaluator walks through `example.conditions`:
- `AtomicCondition` of the current timing → evaluates `func`:
  - `True`: removes this node from the list
  - `False`: removes the entire effect from its list
- `AtomicCondition` of another timing → left pending for a later pass
- `AnyOf` → applies the same logic recursively on children belonging to the current timing
- Empty list → the effect is active
- `AllOf` → like `AnyOf`, but all current-timing children must pass; recurses on children belonging to the current timing


**Concrete condition examples:**

*Momentum 4:*
>"If unit or foe initiates combat after moving to a different space"

```python
condition = [
    AnyOf([
        AtomicCondition("spaces_moved", {}, "static", ...)
    ])
]
```
```json
[
    { "any_of": [
        { "type": "spaces_moved", "params": {} }
    ]}
]
```

*Pair Up 4:*
>"If unit is within 3 spaces of an ally [...] and also, if foe triggers the 'attacks twice' effect"
```python
condition = [
    AtomicCondition("ally_within_spaces", {"min_allies": 1, "spaces": 3}, "static", ...),
    AtomicCondition("triggers_brave",     {"target": "foe"},              "post_strike_sequence", ...)
]
```
```json
[
    { "type": "ally_within_spaces", "params": { "min_allies": 1, "spaces": 3 } },
    { "type": "triggers_brave",     "params": {"target": "foe"} }
]
```

*Atk/Spd Aria:*
>"If unit initiates combat or is within 3 spaces of an ally"
```python
condition = [
    AnyOf([
        AtomicCondition("unit_initiates",     {},                             "static", ...),
        AtomicCondition("ally_within_spaces", {"min_allies": 1, "spaces": 3}, "static", ...)
    ])
]
```
```json
[
    { "any_of": [
        { "type": "unit_initiates",     "params": {} },
        { "type": "ally_within_spaces", "params": { "min_allies": 1, "spaces": 3 } }
    ]}
]
```

*Deep-Blue Bow:*
>"At start of combat, if unit's HP ≥ 25%, [...] and also, if foe uses sword/lance/axe/dragon/beast and unit's Spd ≥ foe's Spd+5"
```python
condition = [
    AtomicCondition("hp_above_pct",    {"unit": "self", "threshold": 25},                       "post_aoe",          ...),
    AtomicCondition("foe_weapon_type", {"types": ["SWORD", "LANCE", "AXE", "DRAGON", "BEAST"]}, "static",            ...),
    AtomicCondition("cbt_stat_check",  {"stat": "spd", "unit": "self", "margin": -5},          "post_combat_stats", ...)
]
```
```json
[
    { "type": "hp_above_pct",     "params": { "unit": "self", "threshold": 25 } },
    { "type": "foe_weapon_type",  "params": { "types": ["SWORD", "LANCE", "AXE", "DRAGON", "BEAST"] } },
    { "type": "cbt_stat_check",   "params": { "stat": "spd", "unit": "self", "margin": -5 } }
]
```

*Eldhrìmnir:*
>"At start of combat, if unit's Res > foe's Res"
```python
condition = [
    AtomicCondition("visible_stat_check", {"stat": "res", "unit": "self", "margin": 0}, "static", ...)
]
```
```json
[
    { "type": "visible_stat_check", "params": { "stat": "res", "unit": "self", "margin": 0 } }
]
```

**`CONDITION_REGISTRY`** : `dict[str, tuple[Timing, Callable[[dict], Callable]]]` defined in `conditions.py`. Maps each condition type to its evaluation timing and its evaluator factory. When an `AtomicCondition` is instantiated, `CONDITION_REGISTRY[type][0]` provides the timing and `CONDITION_REGISTRY[type][1](params)` produces `func`. The benefit is that `params` is captured in the closure once at initialization, rather than being passed on every evaluation.

Example for the two condition types from "Pair Up 4":

```python
def _evaluate_ally_within_spaces(params: dict) -> Callable:
    min_allies = params["min_allies"]
    spaces     = params["spaces"]
    def evaluate(unit: CombatantState, foe: CombatantState) -> bool:
        ...
    return evaluate

def _evaluate_triggers_brave(params: dict) -> Callable:
    def evaluate(unit: CombatantState, foe: CombatantState) -> bool:
        ...
    return evaluate

CONDITION_REGISTRY: dict[str, tuple[Timing, Callable[[dict], Callable]]] = {
    "ally_within_spaces": ("static",               _evaluate_ally_within_spaces),
    "triggers_brave":     ("post_strike_sequence", _evaluate_triggers_brave),
    ...
}
```

Initializing an `AtomicCondition` from a JSON dict looks like:

```python
def _build_atomic_condition(data: dict) -> AtomicCondition:
    type  = data["type"]
    params = data.get("params", {})
    return AtomicCondition(
        type   = type,
        params = params,
        timing = CONDITION_REGISTRY[type][0],
        func   = CONDITION_REGISTRY[type][1](params)
    )
```

---

## JSON Parsing

At startup, three JSON files are parsed to build the in-memory databases.

**Skills**: one file per slot under `backend/skills/` (`weapons.json`, `weapons_refined.json`, `specials.json`, `a_skills.json`, `b_skills.json`, `c_skills.json`, `x_skills.json`), plus `skills.json`, all loaded into `SKILL_DATABASE`. `seals.json` goes into `SEAL_DATABASE`, because seals share names with A/B/C skills. An entry's optional `not_modelled` lists what the engine can't express yet; `set_by_hand` lists what the user enters on the `Unit`. Neither is read by the engine. Each entry in the JSON is transformed into a `Skill` object. The `might`, `range`, and `slaying` fields are read from `visible`. The `grants` become a `StatBlock` (`visible_stats`). Restrictions (`allowed_movement_types`, `allowed_weapon_types`, `is_prf`, etc.) are read directly. The `effects` list is kept as-is as a `list[dict]` — it is not compiled at this stage.

**Statuses**: each entry is transformed into a `Status` object and routed into `BONUS_DATABASE` or `PENALTY_DATABASE` according to its `type` field. The `effects` list is likewise kept as a `list[dict]`.

**Units**: raw data is stored in `UNIT_DATABASE` without instantiation — it is used solely to pre-populate a `Unit`'s fields when the user selects a hero.

**Conditions**: conditions are not compiled when `Skill` and `Status` objects are loaded. They are compiled into `AtomicCondition` objects (with `timing` and `func`) when `Effect` instances are created at the start of each simulation. At that point, `CONDITION_REGISTRY` provides both the timing and the function to produce `func`.

**Validation**: `build_effect` checks each raw effect dict as it is compiled. The `effect` name must be an `EffectType` with an `EFFECT_LIST_MAP` entry, `target` must be `"self"`, `"foe"`, `"ally"` or `"enemy"`, the keys listed for that type in `REQUIRED_PARAMS` (`effects.py`) must be present, and any `strike` / `formula` value must appear in `STRIKE_VALUES` / `FORMULA_NAMES` (`constants.py`; `STRIKE_VALUES` is derived from the `StrikeMatch` enum that `_strike_matches` switches on). Conditions must also resolve in time: each list is consumed right after a particular pass (`effects_start_of_turn` and `effects_AoE` after `static`, `effects_combat_stats` after `post_aoe`, `effects_strike_sequence` after `post_combat_stats`, `effects_pre_combat` and `effects_on_strike` after `post_strike_sequence`, `effects_after_combat` after `post_combat`; `RANGE_EXTENSION` is read after `static` regardless of its list), and an effect gated on a condition with a later timing would be applied with the condition still pending, so it is rejected at load (`LATEST_TIMING_BY_LIST` / `LATEST_TIMING_OVERRIDES` in `effects.py`). A malformed entry raises a `ValueError` naming the effect rather than silently doing nothing. `tests/test_data_integrity.py` runs the same checks over every entry of every JSON file, so a broken skill fails CI before it is ever equipped.

---

## User Flow

1. **Startup**: JSON files are read. `SKILL_DATABASE`, `BONUS_DATABASE`, `PENALTY_DATABASE`, and `UNIT_DATABASE` are built in memory. `BONUS_DATABASE` and `PENALTY_DATABASE` are fed from a single status JSON.
2. **Team building**: the user selects a unit → a `Unit` instance is created from `UNIT_DATABASE` data. The user assigns skills → `Unit` slots receive references to `Skill` objects from `SKILL_DATABASE`. The user adds statuses → `unit.active_statuses` receives references to `Status` objects from `BONUS_DATABASE` or `PENALTY_DATABASE`.
3. **Simulation launch**: the `Skill` and `Status` objects of both units are read to instantiate `Effect` objects (with condition compilation) and distribute them into the 7 lists of each `CombatantState`.

---
## Damage Calculation Pipeline

1. **Base damage** — `max(0, Atk + trunc(Atk × WTA%) − defensive_stat)`.
   Effectiveness comes first: Atk ×1.5, truncated, unless `NEUT_EFFECTIVE`.
   The weapon triangle then adds or takes away a percent of that Atk
   (`_get_wta_percent`: ±20, or the Triangle Adept value unless Cancel
   Affinity reverts it). That percent of Atk is truncated toward zero on its
   own before it is applied, as in the game: at a disadvantage 33 Atk loses
   `trunc(6.6) = 6` and becomes 27, where `trunc(33 × 0.8)` would give 26.
   It is worked out from whole numbers (`Atk × percent / 100`), since a float
   multiplier is not exact: `45 × 1.4` evaluates to `62.99999999999999`.
2. **Fixed / true damage** — `FLAT_DAMAGE_STRIKE` effects added on
   (Change of Fate, Treachery, etc.).
3. **Offensive Special damage** — special-trigger damage boosts.
4. **StaffMod** — staff users deal ×0.5 unless Wrathful.
5. **Percent damage reduction** — all percent DR is expressed as a single
   `PERC_DR_STRIKE` effect type with a `piercable: bool` param:
   - `piercable: true` (default; non-Special sources): reduced by `DR_PIERCE`
     (`pierce_mult`) before stacking, and (⚠ future) halvable by "reduce foe's
     DR%" effects. Multiple pierceable sources stack multiplicatively into
     one product.
   - `piercable: false` (Special-grade, Pavise/Aegis): NOT reduced by
     `DR_PIERCE`, NOT halvable. Kept in its own product, immune to piercing.
   The two products combine multiplicatively (`1 − (1−perc)(1−unpierceable)`)
   and never reach 100% from percentages alone (e.g. Dodge 40% + Archrival
   40% → 64% total, not 80%).
6. **Flat damage reduction** — `FLAT_DR_STRIKE` subtracted, floored at 0.
7. **Damage floor** — `DR_FLOOR` caps the damage at a maximum (Collapsed Star
   "reduce to 1"): if `final_damage > floor`, set to `floor`. Lowest floor wins.
8. **Survival effects** — Miracle / survive-at-1-HP.

Percent DR (step 5) is applied AFTER fixed/true damage (step 2) and offensive
Specials (step 3), matching the wiki. Flat DR (step 6) and the floor (step 7)
come after percent DR.

### AoE Damage Pipeline

`_resolve_aoe` mirrors the same ordering with its own `*_AOE` effect types:

1. **Base damage** — `max(0, floor(coefficient × (visible Atk − visible Def)))`,
   using the foe's Res for magical units and `min(Def, Res)` under `HEXBLADE_AOE`.
   Visible (stat-screen) values are used, since AoE resolves before in-combat
   stats exist.
2. **Fixed damage** — `FLAT_DAMAGE_AOE` added on.
3. **Percent damage reduction** — `PERC_DR_AOE` sources stack multiplicatively
   and the surviving damage rounds UP. There is no AoE pierce.
4. **Flat damage reduction** — `FLAT_DR_AOE` subtracted, floored at 0.
5. **Survival** — AoE damage cannot kill: the foe's HP floors at 1.

## Simulation Timeline

Resolution and evaluation alternate, so that each list is filtered before the
step that consumes it reads it.

1. Build `self.combatant_states` for both units.

2. Call `_initialize`: processes `effects_start_of_turn`, granting visible stats and statuses (every condition is checked before any grant is applied). It fills `visible_stats` before the checks, so they compare the stat screen without this turn's grants, and again once the grants have landed. Its conditions are evaluated eagerly by `_start_of_turn_conditions_pass`, outside the timing system.

3. Call `_compute_counts`: tallies `bonus_count` / `penalty_count` from the bonus and penalty statuses, the ones just granted at start of turn included. Visible buffs and debuffs don't count.

4. Call `_distribute_effects`: parses both units' skills, statuses (granted ones included) and Divine Veins to create `Effect` objects and distribute them into the 7 lists.

5. Call `_evaluate_conditions("static")`: everything the engine never computes — initiation, map context, visible stats, counts, weapon type.

6. Call `_range_calculation`: settles the effective range this combat happens at.

7. Call `_resolve_aoe`: processes `effects_AoE`, including `TRIGGER_AOE_NEUT`.

8. Call `_evaluate_conditions("post_aoe")`: HP percentages, now that AoE damage has landed.

9. Call `_combat_stat_calculations`: fills `visible_buffs_eff` / `visible_debuffs_eff` (the visible buffs and debuffs left after `BONUS_NEUT` / `PENALTY_NEUT`), starts the combat stats from `visible_stats` with the neutralized buffs taken off and the neutralized debuffs given back, then processes `effects_combat_stats` and computes the in-combat stats for both units. Everything after this step reads the `_eff` fields; earlier steps (start of turn, AoE) read `visible_buffs` / `visible_debuffs`.

10. Call `_evaluate_conditions("post_combat_stats")`: in-combat stat comparisons.

11. Call `_determine_strike_sequence`: processes `effects_strike_sequence` to determine the strike sequence.

12. Call `_evaluate_conditions("post_strike_sequence")`: conditions reading the resolved sequence, e.g. whether the foe triggers the "attacks twice" effect.

13. Call `_resolve_combat`: snapshots `cd_start_of_cbt`, runs `_resolve_pre_combat` (`effects_pre_combat`: Flared Sparrow, BoL, etc.), applies twin, special denial and the defensive stat, then loops over the strike sequence consulting `effects_on_strike`. Each strike adds 1 to the striker's `strike_count`.

14. Call `_evaluate_conditions("post_combat")`: conditions reading what happened in combat, e.g. whether the unit attacked.

15. Call `_resolve_after_combat`: processes `effects_after_combat`. The strike loop has already stopped at the first unit to reach 0 HP. That unit's HP is left as is, so overkill stays negative; it gets no after-combat effect, and the damage its side put on the survivor (`applied_by` `"foe"` / `"enemy"`) doesn't land unless its params set `even_if_user_defeated: true`. The survivor's own still do.

---

## Appendix — Reference Tables

### A - Effect Type Reference

---
#### `effects_start_of_turn`

Processed by `_initialize` before combat begins. These grant visible stats and statuses to a unit (or foe) at the start of the turn. Grants are written per-combat onto the `CombatantState` (`visible_buffs` / `visible_debuffs` / `granted_great_talent` / `granted_statuses`), never mutating the `Unit`, so repeated simulations stay isolated.

| Effect | FEH accurate Description | Details | `params`|
|---|---|---|---|
| `GRANT_VISIBLE_BUFF` | Grants visible stat bonuses to unit at start of turn | **Granted to unit**. Magnitudes (must be ≥ 0; a negative value fails at load); per stat, the highest wins against other grants and against the unit's own visible buff — bonuses don't stack. Feeds `CombatantState.visible_stats`. Only the stats being changed need be listed. | `{ stats: { atk: int, spd: int, defense: int, res: int } }` |
| `INFLICT_VISIBLE_DEBUFF` | Inflicts visible stat penalties on unit at start of turn | **Inflicted on unit**. Magnitudes (must be ≥ 0); per stat the highest wins, penalties don't stack either. Feeds `CombatantState.visible_stats`. A Ploy is `target: "foe"` with this effect. | `{ stats: { atk: int, spd: int, defense: int, res: int } }` |
| `GRANT_STATUS` | Grants a named status to unit at start of turn | **Granted/inflicted to unit**, even if it is a penalty. Status looked up by name in `BONUS_DATABASE` / `PENALTY_DATABASE` and appended to `granted_statuses`. From there it acts like a status the unit already had: its effects apply this combat and it counts as a bonus or penalty. Skipped if the target already has a status of that name (in `active_statuses` or `granted_statuses`), so statuses aren't duplicated. Ignored if status name isn't found in the databases .| `{ status: str }` |
| `GRANT_GREAT_TALENT` | Grants Great Talent+X to unit's stats at start of turn, up to a cap | **Granted to unit**, before this combat's stats are read. Each listed stat is raised separately toward `max`: never lowered, never pushed past `max` by this effect, so a unit already above it from a more generous source is left alone. No `max` = uncapped. Several grants apply from the lowest `max` to the highest: +5 up to 5 and +5 up to 10 give 10. Stats must be among Atk/Spd/Def/Res. Grants that happen outside combat (Instruct-style assists) are entered directly in `Unit.great_talent`. | `{ stats: { atk: int, spd: int, defense: int, res: int }, max: int }` |

#### `effects_AoE`

| Effect | FEH accurate Description | Details | `params`|
|---|---|---|---|
| `TRIGGER_AOE` | Before combat foe takes damage | **When unit triggers an AoE special**, damage is inflicted to the foe and its base value is equal to the unit's attack minus foe's defensive's stat at that time of the combat multiplied by the coefficient. | `{ coefficient: float }` |
| `TRIGGER_AOE_NEUT` | Unit cannot trigger Specials before combat | **Applied to unit**. Presence flag: the unit's AoE special doesn't trigger and its cooldown isn't reset. | `{}` |
| `FLAT_DAMAGE_AOE` | Unit deals +X damage when dealing damage with a Special triggered before combat | **When unit triggers an AoE special**, additional are damage added after base damage calculation. | `{ formula: str, multiplier: float, flat: int, min: int, max: int }` |
| `FLAT_DR_AOE` | Reduce damage by X when foe deals damage with a Special triggered before combat | **When foe triggers an AoE special**, sources add up and are applied last, after `PERC_DR_AOE`: `damage = max(0, damage_after_PERC_DR_AOE − X)`. | `{ formula: str, multiplier: float, flat: int, min: int, max: int }` |
| `PERC_DR_AOE` | Reduce damage by X% when foe deals damage with a Special triggered before combat | **When foe triggers an AoE special**, sources stack multiplicatively (two 40% sources give 64%, not 80%). Nothing pierces it: `DR_PIERCE` only weakens `PERC_DR_STRIKE`. Applied after `FLAT_DAMAGE_AOE` and before `FLAT_DR_AOE`; the surviving damage rounds UP. | `{ formula: str, multiplier: float, flat: int, min: int, max: int }` |
| `HEXBLADE_AOE` | Calculates damage using the lower of foe's Def or Res when dealing damage with a Special triggered before combat | **When unit triggers an AoE special**, calculation uses the foe's lower defensive stat at that time of the combat | `{}` |
| `HEXBLADE_AOE_NEUT` | Neutralizes "calculates damage using the lower of Def or Res" for Specials triggered before combat | **Applied to unit**. Held by the unit hit by the AoE. Presence flag: cancels the foe's `HEXBLADE_AOE`, restoring the stat the foe's weapon normally targets. | `{}` |
| `PULSE_AOE` | Grants Special cooldown count -X to unit before Special triggers before combat | **Applies to unit**. Unit's special cooldown is reduced right before checking if the unit triggers an AoE special | `{ formula: str, multiplier: float, flat: int, min: int, max: int }` |

#### `effects_combat_stats`

| Effect | FEH accurate Description | Details | `params`|
|---|---|---|---|
| `STAT_BOOST` | Grants +X to specific stats to unit | **Granted to unit** during combat, on top of its visible stats. | `{ stats: list[str] } + { formula: str, multiplier: float, flat: int, min: int, max: int }` |
| `STAT_DAUNT` | Inflicts -X to specific stats to unit | **Inflicted to unit**. The resolved magnitude is negated, so a positive `flat` still lowers the stat. | `{ stats: list[str] } + { formula: str, multiplier: float, flat: int, min: int, max: int }` |
| `BONUS_NEUT` | Neutralizes bonuses to specific stats on unit | **Applied to unit** and read from its own state: zeroes the listed stats in the unit's `visible_buffs_eff`. A Lull-style skill uses `target: "foe"`. An in-combat swing: the unit's combat stat starts from its `visible_stats` minus the whole buff, including any part the 99 cap hid, so 99 Atk with a useless +6 fights at 93. | `{ stats: list[str] }` |
| `PENALTY_NEUT` | Neutralizes penalties to specific stats on unit | **Applied to unit** and read from its own state: zeroes the listed stats in the unit's `visible_debuffs_eff`. An in-combat swing: the whole debuff is added back to `visible_stats`, even the part the 99 cap hid, so the combat stat can pass 99. | `{ stats: list[str] }` |
| `BONUS_DOUBLER` | Grants bonus to Atk/Spd/Def/Res during combat = current bonus on each of unit's stats. Calculates each stat bonus independently. | **Applied to unit**. Reads `visible_buffs_eff` per stat, including any part the 99 cap wasted, and adds it to the uncapped combat stats. Inert on the stats a `BONUS_NEUT` on the unit neutralizes. Every source stacks. The [Bonus Doubler] status and the Bonus Doubler 3 skill are both this effect. | `{ stats: list[str] }` (optional, default all four) |
| `FRINGE_BONUS` | Grants bonus to Atk/Spd/Def/Res+X to unit during combat (X = highest bonus on each stat between unit and allies within 2 spaces of unit; calculates each stat bonus independently). | **Applied to unit**. Per stat, the higher of `visible_buffs_eff` and `Unit.ally_bonuses_within_2_spaces`, a per-stat block the user enters; it is only read while `allies_within_2_spaces > 0`. Stacks like `BONUS_DOUBLER`, but the foe's Lull only zeroes the unit's own half: as long as an ally within 2 spaces supplies a bonus, Fringe keeps granting it. The [Fringe Bonus] status and the Bonus Doubler 4 skill are both this effect. | `{ stats: list[str] }` (optional, default all four) |
| `PENALTY_DOUBLER` | Inflicts penalty on unit's Atk/Spd/Def/Res during combat = any current penalty on each of those stats. Calculates each stat penalty independently. | **Applied to unit**: the [Foe Penalty Doubler] status is this effect with `target: "self"` on the afflicted unit; a skill inflicting it on the foe uses `target: "foe"`. Reads `visible_debuffs_eff` per stat and subtracts it from combat stats. Inert on the stats the unit's `PENALTY_NEUT` neutralizes. Every source stacks. | `{ stats: list[str] }` (optional, default all four) |
| `SABOTAGE` | Inflicts penalty on unit's Atk/Spd/Def/Res during combat = any current penalty on each of those stats between unit and allies within 2 spaces of unit. Calculates each stat penalty independently. | **Applied to unit** (the [Sabotage] status, `target: "self"`). Per stat, the higher of `visible_debuffs_eff` and `Unit.ally_penalties_within_2_spaces`, user-entered and only read while `allies_within_2_spaces > 0`. Stacks like `PENALTY_DOUBLER`, but `PENALTY_NEUT` only zeroes the unit's own half: an ally's penalty within 2 spaces still lands. | `{ stats: list[str] }` (optional, default all four) |
| `FEUD` | Disables skills of unit's allies during combat | **Applied to unit**: sits on the unit whose allies are disabled, so Red Feud 3 uses `target: "foe"` and the [Feud] debuff `target: "self"`. Strips `"ally"` effects on the unit and the `"enemy"` effects those allies put on the foe. Mirrors Blue Feud 3 — *"disables skills of all blue foes, excluding foe in combat. If in combat against a blue foe, disables skills of all foes, excluding foe in combat"* — so with `colors` an ally is disabled if its own colour is listed, or every ally is if the unit itself is of a listed colour; without `colors`, every ally. The skill's "inflicts −4" half is not part of this effect: it lives in the skill's JSON as a `STAT_DAUNT` gated on the `foe_color` condition. Applied after the `static` and `post_aoe` condition passes; a Feud gated on a later timing is rejected at load. Statuses and Divine Veins are not skills and are never stripped. | `{ colors: list[str] }` (optional, `Color` names) |
| `PHANTOM_STAT` | If a skill compare unit's stat to a foe's or ally's, treats unit's stat as if granted +X | **Applied to unit**, after `STAT_BOOST` / `STAT_DAUNT`. Accumulates into `phantom_bonus` instead of `combat_stats`, so it is only visible through `CombatantState.cbt_stat_with_phantom()` By calling the right key in the formula used, Dodge-style Spd-difference DR sees it while follow-up eligibility and Potent checks do not. | `{ stats: list[str] } + { formula: str, multiplier: float, flat: int, min: int, max: int }` |
| `RANGE_EXTENSION` | Unit can attack foes within specific range | **Applied to unit**. Only the initiator's is read, since the initiator's engagement range sets the distance for the whole combat. `min == max` forces the value, otherwise `Unit.chosen_range` (the user's pick) is used. | `{ min: int, max: int }` |

#### `effects_strike_sequence`

| Effect | FEH accurate Description | Details | `params`|
|---|---|---|---|
| `FU_DENY` | Foe cannot make follow-up attack | **Applied to foe**, and subtracted from the FOE's follow-up count. Counted, not boolean: several sources add up. | `{}` |
| `GFU` | Unit makes a guaranteed follow-up | **Applied to unit**. Counted too, and cancels out against the foe's `FU_DENY` in `GFU - denials + spd_check`. | `{}` |
| `OFF_NFU` | Neutralizes effects that prevent unit's follow-up attacks | **Applied to unit**. Boolean, wipes the foe's `FU_DENY` count entirely rather than decrementing it. | `{}` |
| `DEF_NFU` | Neutralizes effects that guarantee foe's follow-up attacks | **Applied to foe**. Boolean, wipes the foe's `GFU` count entirely. | `{}` |
| `BRAVE` | Unit attacks twice | **Applied to unit**. Doubles unit's attacks excepting `POTENT` ones. | `{}` |
| `POTENT` | Triggers an additional follow-up attack immediately after unit's standard follow-up attack | **Applied to unit**. Appended after the standard follow-up. The Potent strike deals `damage_pct`% of normal damage; `damage_pct_if_fu` replaces it when the unit already made a follow-up or triggers Brave. Highest percentage among sources wins, they do not stack. | `{ damage_pct: int, damage_pct_if_fu: int }` |
| `VANTAGE` | Unit can counterattack before foe's first attack | **Applied to unit**. Only the defender's is read, since the initiator already strikes first. Moves the defender's first strike to the front of the sequence. | `{}` |
| `VANTAGE_NEUT` | Neutralizes effects that allow unit to counterattack before foe's first attack | **Applied to foe**. Held by the initiator, cancels the defender's Vantage. | `{}` |
| `DESPERATION` | Unit can make a follow-up attack before foe can counterattack | **Applied to unit**. Only the initiator's is read. Moves the initiator's follow-ups ahead of the defender's counter. | `{}` |
| `DESPERATION_NEUT` | Neutralizes effects that allow foe to make a follow-up attack before unit's next attack  | **Applied to foe**. Held by the defender, cancels the initiator's Desperation. | `{}` |
| `COUNTERATTACK` | Unit can counterattack regardless of foe's range | **Applied to unit**. Only the defender's is read. Without it the defender only counters when the combat range matches its own weapon's base range. It does not bypass `FLASH`, which is checked separately. | `{}` |
| `FLASH` | Unit cannot counterattack | **Applied to unit**. Only the defender's is read, since the initiator never counterattacks. Clears the defender's strikes, as does failing the range check. | `{}` |
| `FLASH_NEUT` | Neutralizes effects that prevent unit's counterattacks | **Applied to unit**. Held by the defender, alongside the Flash it cancels. Does not bypass the range check. | `{}` |
| `OFF_FROZEN` | Decreases Spd difference necessary for unit to make a follow-up attack by X | **Applied to unit**. Summed, then folded into that unit's own threshold: `spd_diff > 5 - OFF_FROZEN + DEF_FROZEN`. | `{ formula: str, multiplier: float, flat: int, min: int, max: int }` |
| `DEF_FROZEN` | Increases Spd difference necessary for unit to make a follow-up attack by X | **Applied to unit**. Held by the unit it hinders. Raises that same threshold. | `{ formula: str, multiplier: float, flat: int, min: int, max: int }` |

#### `effects_pre_combat`

| Effect | FEH accurate Description | Details | `params`|
|---|---|---|---|
| `BURN_DAMAGE` | Deals damage to unit as combat begins | **Applied to unit**. Sources add up, and HP is floored at 1. Distinct from AoE damage (`TRIGGER_AOE`): burn lands after every condition pass, so it never moves an HP check, while AoE lands before the start-of-combat snapshot and does. | `{ formula: str, multiplier: float, flat: int, min: int, max: int }` |
| `BURN_HEAL` | Restores HP to unit as combat begins | **Applied to unit**. Only the largest source applies, the heal caps at max HP. A heal that also restores burn damage (Breath of Life 4's "+ damage dealt to unit as combat begins") adds the `burn_taken` formula to its own value, as a nested `flat` block when the base is itself a formula, so that part competes with the rest of its heal and is never added on top of another source. | `{ formula: str, multiplier: float, flat: int or formula block, min: int, max: int }` |

#### `effects_on_strike`

| Effect | FEH accurate Description | Details | `params`|
|---|---|---|---|
| `DR_PIERCE` | Reduces the percentage of foe's non-Special "reduces damage by X%" skill | **Applied to foe**. Held by the striking unit and strike-matched. `value` is a percentage; several sources multiply together into a single piercing multiplier. | `{ value: int, strike: str }` |
| `HEXBLADE_STRIKE` | Calculates damage using the lower of foe's Def or Res | **Applied to unit**. Held by the striking unit. Presence flag, not strike-matched: `_determine_defensive_stat` targets the lower of the foe's two defensive stats for every strike. | `{}` |
| `NEUT_HEXBLADE_STRIKE` | Neutralizes "calculates damage using the lower of Def or Res" during combat | **Applied to unit**. Held by the unit being struck. Presence flag: cancels the foe's `HEXBLADE_STRIKE`, restoring the stat the foe's weapon normally targets. | `{}` |
| `EFFECTIVE` | Effective against specific unit type | **Applied to unit**. Held by the striking unit and strike-matched. Multiplies raw Atk by 1.5 (truncated) before the Weapon Triangle. Only units matching one of the lists are hit; two empty lists hit everyone. A weapon entry can name a colour (`"COLORLESS BOW"`). | `{ movement_types: list[str], weapon_types: list[str] }` |
| `NEUT_EFFECTIVE` | Neutralizes 'effective against specific unit type' | **Applied to unit**. Held by the unit being struck. Presence flag, not strike-matched; cancels the 1.5× for the listed types, or for all of them when both lists are empty. | `{ movement_types: list[str], weapon_types: list[str] }` |
| `SPECIAL_TRIGGER_NEUT` | Unit cannot trigger Specials during combat | **Applied to unit**, strike-matched. Only the flag matching that unit's `special_type` counts. The cooldown is held at 0 rather than spent, so the Special can still trigger on a later strike once the effect stops matching. | `{ off: bool, def: bool, strike: str }` |
| `FLAT_DR_STRIKE` | Reduce damage from foe's attacks by X during combat | **Applied to unit**. Held by the unit being struck and strike-matched. Sources add up and are subtracted after percentage DR; damage floors at 0. | `{ formula: str, multiplier: float, flat: int, min: int, max: int, strike: str }` |
| `PERC_DR_STRIKE` | Reduce damage from foe's attacks during combat by X% | **Applied to unit**. Held by the unit being struck and strike-matched. Sources stack multiplicatively and the surviving damage rounds UP. `piercable: false` implies its special DR. It is potentially trigger-capped: `max_triggers` (`-1` = unlimited) counted per effect in `special_dr_count`, raised by `TWIN`. | `{ formula: str, multiplier: float, flat: int, min: int, max: int, strike: str, piercable: bool, max_triggers: int }` |
| `TWIN` | Any "reduces damage by X%" effect can be triggered a new max of times | **Applied to unit**. Held by the unit being struck. Raises the `max_triggers` cap of that unit's non-piercable DR sources; `value: -1` means unlimited. Highest value wins, sources do not stack. | `{ value: int }` |
| `FLAT_DAMAGE_STRIKE` | Unit deals +X damage | **Applied to unit**. Held by the striking unit and strike-matched. Sources add up and land before any damage reduction. | `{ formula: str, multiplier: float, flat: int, min: int, max: int, strike: str }` |
| `REFLEX` | Unit's next attack deals damage = total damage reduced from foe's first strike | **Applied to unit**. Held by the unit being struck. Not strike-matched: only the foe's first strike of the combat (the first strike of its first attack, never a brave second hit) is reflected. Adds the damage negated on that strike (percent and flat DR, after the staff halving, plus what `MIRACLE` prevented) to `reflect_bucket`; the unit's very next strike spends the whole bucket as true damage, so the reflection lands once per combat. Sources stack: each Reflex adds the full amount. | `{}` |
| `BRIAR` | Unit's next attack deals damage = X% of foe's first strike damage prior to reduction | **Applied to unit**. Held by the unit being struck. Not strike-matched: like `REFLEX`, it only reads the foe's first strike of the combat. Adds `floor(pre-reduction damage × X / 100)` to `reflect_bucket`, spent the same way as `REFLEX`. X is the resolved formula block (`flat` for a fixed percent); only the highest X among sources applies. | `{ formula: str, multiplier: float, flat: int, min: int, max: int }` |
| `PULSE_STRIKE` | Grants Special count -X to unit | **Applied to unit**, strike-matched from that unit's own side. Resolved for both combatants at the top of the strike, before the Special-ready check. `attacker: "unit"` limits it to this unit\'s own attacks ("before unit\'s first attack"), `"foe"` to the foe\'s; without it either side\'s matching strike counts. `cap_cd_start_of_cbt` caps the reduction at `cd_start_of_cbt`, the cooldown the unit had entering combat. | `{ formula: str, multiplier: float, flat: int, min: int, max: int, strike: str, cap_cd_start_of_cbt: bool }` |
| `SCOWL_STRIKE` | Inflicts Special cooldown count + X on unit | **Applied to unit**. Summed and netted against `PULSE_STRIKE` in a single clamp, floored at 0, never past the maximum cooldown. Takes the same `attacker` param, read from the unit holding the effect. | `{ formula: str, multiplier: float, flat: int, min: int, max: int, strike: str }` |
| `HEAL_STRIKE` | When unit deals damage to foe , restores X HP to unit| **Applied to unit**. Held by the striking unit and strike-matched. Sources add up, the heal caps at max HP. Resolved on every matching strike, including one that deals 0 damage. | `{ formula: str, multiplier: float, flat: int, min: int, max: int, strike: str }` |
| `OFF_BREATH` | Grants Special cooldown charge +1 per unit's attack | **Applied to unit**, read when that unit is the striker. Presence flag, not strike-matched: +1 on top of the standard +1. Skipped on a strike where that unit's Special actually triggers, since the cooldown resets instead. | `{}` |
| `DEF_BREATH` | Grants Special cooldown charge +1 per foe's attack | **Applied to unit**, read when that unit is the target. Presence flag, not strike-matched: +1 on top of the standard +1. Skipped on a strike where that unit's Special actually triggers, since the cooldown resets instead. | `{}` |
| `BREATH_NEUT` | Neutralizes effects that grant "Special cooldown charge +X" on unit | **Applied to unit**, and read from the same list as the `OFF_BREATH` or `DEF_BREATH` it cancels. Presence flag. | `{}` |
| `OFF_GUARD` | Inflicts Special cooldown charge -1 per foe's attack | **Applied to unit**, read when that unit is the target. | `{}` |
| `DEF_GUARD` | Inflicts Special cooldown charge -1 per unit's attack | **Applied to unit**, read when that unit is the striker. | `{}` |
| `GUARD_NEUT` | Neutralizes effects that inflict "Special cooldown charge -X" on unit | **Applied to unit**. Presence flag, cancels both `OFF_GUARD` and `DEF_GUARD` on that unit. | `{}` |
| `DR_FLOOR` | Reduces damage foe's attack to a maximum of X during combat | **Applied to unit**. Held by the unit being struck and strike-matched. X is resolved via the formula block ("floor to 1" is `flat: 1`). The lowest floor among sources wins, applied after flat DR. | `{ formula: str, multiplier: float, flat: int, min: int, max: int, strike: str }` |
| `DEEP_WOUNDS_IN_CBT` | Unit cannot be healed during combat | **Applied to unit**. Covers pre-combat and per-strike heals, stored in the afflicted unit's list and checked against that unit's own heals. | `{}` |
| `NEUT_DEEP_WOUNDS_IN_CBT` | Neutralizes effects that prevent unit from healing during combat | **Applied to unit**. Self-protective: lives in the protected unit's own list, checked alongside any Deep Wounds afflicting that same unit. | `{}` |
| `REDUCE_DEEP_WOUNDS_IN_CBT` | Reduces effects that prevent unit from healing during combat by X% | **Applied to unit**. Lets a % of healing through. Multiple sources stack multiplicatively. | `{ formula: str, multiplier: float, flat: int, min: int, max: int }` |
| `TRIANGLE_ADEPT` | If unit has weapon-triangle advantage, boosts Atk by 20% through its next action, and if unit has weapon-triangle disadvantage, reduces Atk by20% through its next action | **Applied to unit**, though read from either combatant's list. Amplifies an existing Weapon Triangle advantage to a larger magnitude. Never creates advantage where none exists. Highest source wins; empty `params` default to 40%. `flat` is the whole percent of Atk gained or lost in total, in place of the base 20, and is applied as step 1 of the damage pipeline describes. | `{ flat: int }` |
| `CANCEL_AFFINITY` | If unit has weapon-triangle disadvantage, reverses weapon-triangle advantage granted by foe's skills | **Applied to unit**, though read from either combatant's list. Reverts the Weapon Triangle to its base ±20%. Presence flag. | `{}` |
| `COLORLESS_ADVANTAGE` | Grants weapon-triangle advantage against colorless foes and inflicts weapon-triangle disadvantage on colorless foes | **Applied to unit**. Read from either combatant's list in `_check_color_advantage`, before the plain colour comparison. | `{}` |
| `STAFF_FULL_DAMAGE` | Calculates damage from staff like other weapons | **Applied to unit**. Presence flag, read from the striker's own list in `_staff_full_damage`. | `{}` |
| `MIRACLE` | If unit's HP > 1 and foe would reduce unit's HP to 0 during combat, unit survives with 1 HP | **Applied to unit**. `special: true` = Special-grade miracle: needs the Special ready, cannot be neutralized. Otherwise skill miracle: once per combat (`miracle_used`), neutralized by `MIRACLE_NEUT` on the striker. If both kinds can trigger on the same hit, both are used; if only one can, the other stays available for a later hit. | `{ special: bool }` |
| `MIRACLE_NEUT` | Neutralizes foe's non-Special "If unit's HP > 1 and foe would reduce unit's HP to 0 during combat, unit survives with 1 HP" effects (Fatal Smoke) | **Applied to foe**. Held by the striking unit. Affects skill miracle only, not special miracle. Presence flag. | `{}` |

#### `effects_after_combat`

Read by `_resolve_after_combat` once the strike loop is over (step 15). A unit at 0 HP or below gets none of them. The `DAMAGE_POST_CBT` a dead unit's side put on the survivor only lands when its params set `even_if_user_defeated: true` (optional, default false). That flag is the wiki's "if unit attacked" rule, where the user doesn't need to survive (Pain, Essence Drain), and such effects pair it with the `unit_attacked` condition; plain after-combat and "if unit initiates" effects need the user alive (Fury, Poison Strike). The Deep Wounds rows are checked by `_apply_healing` rather than fired, and the rule doesn't apply to them.

| Effect | FEH accurate Description | Details | `params`|
|---|---|---|---|
| `HEAL_POST_CBT` | Restores X HP to unit after combat | **Applied to unit**. Sources add up, the heal goes through the post-combat \[Deep Wounds] check and caps at max HP. | `{ formula: str, multiplier: float, flat: int, min: int, max: int }` |
| `GRANT_GREAT_TALENT_POST_CBT` | Grants Great Talent+X to unit's stats after combat, up to a cap | **Granted to unit** once the fight is over, so it never affects this combat. Same per-stat cap rule as `GRANT_GREAT_TALENT`. | `{ stats: { atk: int, spd: int, defense: int, res: int }, max: int }` |
| `DAMAGE_POST_CBT` | After combat, deals X damage to unit | **Applied to unit**: sits on the unit that takes the damage, so Poison Strike (*"deals 10 damage to foe after combat"*) uses `target: "foe"`, the same way `BURN_DAMAGE` does. Sources add up; floors at 1 HP. | `{ formula: str, multiplier: float, flat: int, min: int, max: int, even_if_user_defeated: bool }` |
| `DEEP_WOUNDS_POST_CBT` | Unit cannot be healed after combat | **Applied to unit**. Blocks post-combat healing only; `DEEP_WOUNDS_IN_CBT` is checked on its own list and neither gates the other. | `{}` |
| `NEUT_DEEP_WOUNDS_POST_CBT` | Neutralizes effects that prevent unit from healing after combat | **Applied to unit**. Presence flag, lifts the post-combat block entirely. | `{}` |
| `REDUCE_DEEP_WOUNDS_POST_CBT` | Reduces effects that prevent unit from healing after combat by X% | **Applied to unit**. Lets a % of healing through, stacks multiplicatively, rounds UP. Without it, post-combat healing stays fully blocked. | `{ formula: str, multiplier: float, flat: int, min: int, max: int }` |

---

### B - `strike` Value Reference

Used in the `params` of `effects_on_strike` effects to specify which strikes the effect applies to.

In the Special-related values below, "unit" means the combatant who **owns the effect** and "foe" their opponent, whichever side of the strike each happens to be on. `_ready` means that side has a Special equipped whose cooldown has reached 0 and it *could* trigger. `_triggers` means it actually does trigger on this exact strike, which additionally requires its type to match its role here (an offensive Special while attacking, a defensive one while being attacked).

| Value | Applies |
|---|---|
| `every_strike` | Every strike of the sequence |
| `first_strike` | First attack, excluding the brave second hit |
| `first_attack` | First attack, including the brave second hit |
| `first_attack_brave` | Only the brave second hit of the first attack |
| `first_follow_up` | First follow-up attack, excluding the brave second hit |
| `follow_up` | Follow-up attack, including the brave second hit |
| `follow_up_brave` | Only the brave second hit of a follow-up attack |
| `both_first_strikes` | Every strike that is not a brave second hit (first attack and follow-up alike) |
| `both_second_strikes` | Every brave second hit (first attack and follow-up alike) |
| `consecutive` | Strikes made back-to-back by the same combatant |
| `unit_special_triggers` | When unit's Special triggers on this strike |
| `foe_special_triggers` | When foe's Special triggers on this strike |
| `unit_special_ready` | When unit's Special is ready, whether or not it triggers |
| `foe_special_ready` | When foe's Special is ready, whether or not it triggers |
| `any_special_ready` | When either combatant's Special is ready |
| `unit_special_ready_or_triggered` | When unit's Special is ready, or has already triggered this combat (area-of-effect included) |
| `foe_special_ready_or_triggered` | When foe's Special is ready, or has already triggered this combat |
| `any_special_ready_or_triggered` | When either combatant's Special is ready, or either has already triggered one this combat (Ice Wall) |

---

### C - `formula` Value Reference

Formula names resolve to raw game quantities; skill-specific offsets and caps live in the params (`flat` for offsets, `min`/`max` for clamps), not baked into the formula. For example, the Liberate "+4, max 8" is `"formula": "bonus_count", "multiplier": 1, "flat": 4, "max": 8`, and Dodge's "Spd diff ×4, max 40%" is `"formula": "phantom_spd_diff", "multiplier": 4, "min": 0, "max": 40`.

`flat` can also be a nested formula block, resolved the same way and added on, so one value can sum two quantities. For example, Breath of Life 4's heal of 40% of max HP plus the HP burn took is `"formula": "unit_max_hp", "multiplier": 0.4, "flat": {"formula": "burn_taken", "multiplier": 1}`.

| Value | Resolves to | Extra params |
|---|---|---|
| `""` (empty) | `0` — only the `flat` component applies | — |
| `bonus_count` | Number of bonus statuses on the unit | — |
| `all_bonus_penalty_both` | Sum of bonus + penalty counts on **both** unit and foe (Empathy) | — |
| `spaces_moved` | Spaces the unit moved before combat (Incited / Truly Incited) | — |
| `sum_visible_buffs` | Sum of the unit's `visible_buffs_eff`, including any part the 99 cap wasted (Treachery). Before combat stats are computed, `visible_buffs` | — |
| `sum_foe_visible_debuffs` | Sum of the foe's `visible_debuffs_eff`, cap-independent (Dominance). Before combat stats are computed, `visible_debuffs` | — |
| `unit_max_hp` | Unit's max HP (percent heals: pair with `multiplier`) | — |
| `burn_taken` | HP that `BURN_DAMAGE` actually took from the unit this combat, after the 1-HP floor; never AoE damage. Only known once burn has landed, so only `BURN_HEAL` may read it (checked at load) | — |
| `phantom_spd_diff` | `unit_spd - foe_spd`, in-combat, **including Phantom Spd**, floored at 0 (Dodge: pair with `multiplier`/`max` for the cap). Distinct from the plain `spd_diff` locals used by the follow-up check and `potent_spd_check`, which deliberately exclude Phantom. | — |
| `foe_penalty_count` | Number of penalty statuses on the foe (Creation Pulse: pair with `max` for the cap) | — |
| `unit_cbt_atk` | Unit's in-combat Atk | — |
| `unit_cbt_spd` | Unit's in-combat Spd | — |
| `unit_cbt_def` | Unit's in-combat Def | — |
| `unit_cbt_res` | Unit's in-combat Res | — |
| `max_cooldown` | Unit's max Special cooldown count value | — |
| `foe_bonus_count` | Number of bonus statuses on the foe | — |
| `unit_penalty_count` | Number of penalty statuses on the unit (Shackles) | — |
| `foe_cbt_atk` | Foe's in-combat Atk | — |
| `foe_cbt_spd` | Foe's in-combat Spd | — |
| `foe_cbt_def` | Foe's in-combat Def | — |
| `foe_cbt_res` | Foe's in-combat Res | — |
| `unit_visible_atk` | Unit's Atk at start of combat (the stat screen). Use it in `STAT_BOOST` / `STAT_DAUNT`, where in-combat stats are still being built | — |
| `unit_visible_spd` | Same, Spd | — |
| `unit_visible_def` | Same, Def | — |
| `unit_visible_res` | Same, Res | — |
| `foe_visible_atk` | Foe's Atk at start of combat | — |
| `foe_visible_spd` | Same, Spd | — |
| `foe_visible_def` | Same, Def | — |
| `foe_visible_res` | Same, Res | — |
| `visible_stat_lead` | Unit's stat minus foe's at start of combat, floored at 0 ("difference between Def stats before combat") | `stat` |
| `initiator_spaces_moved` | Spaces moved by whoever initiated combat, set on `Unit.spaces_moved` | — |
| `cd_start_of_cbt` | Unit's Special cooldown as combat opened | — |
| `hp_lost_in_cbt` | Unit's HP at start of combat minus its current HP, floored at 0 | — |
| `unit_strike_count` | Times the unit has attacked this combat, current attack included | — |
| `foe_strike_count` | Times the foe has attacked this combat, current attack included | — |
| `allies_within_1_space` | Allies adjacent to the unit | — |
| `allies_within_2_spaces` | Allies within 2 spaces of the unit | — |
| `allies_within_3_spaces` | Allies within 3 spaces of the unit | — |
| `allies_within_3_rows_cols` | Allies within 3 rows or 3 columns of the unit | — |
| `foe_allies_within_1_space` | Same counts around the foe, the foe excluded. "Including target" adds `flat: 1` | — |
| `foe_allies_within_2_spaces` | See above | — |
| `foe_allies_within_3_spaces` | See above | — |
| `foe_allies_within_3_rows_cols` | See above | — |
| `allies_with_status` | Allies on the map holding a status, from `Unit.allies_with_status`. "Including unit" adds `flat: 1` | `status` |
| `highest_bonus_total` | Highest total of visible bonuses between the unit and `Unit.highest_ally_bonus_total` | `stats` (optional) |
| `foe_highest_penalty_total` | Highest total of visible penalties between the foe and its `highest_ally_penalty_total` | — |
| `foe_visible_buff` | Foe's visible bonus on one stat | `stat` |
| `foe_fringe_buff` | Highest bonus on one stat between the foe and its allies within 2 spaces | `stat` |
| `foe_visible_debuff` | Foe's visible penalty on one stat | `stat` |
| `unit_visible_debuff` | Unit's visible penalty on one stat (Grand Strategy) | `stat` |
| `unit_great_talent` | Unit's Great Talent on one stat | `stat` |
| `foe_great_talent` | Foe's Great Talent on one stat | `stat` |
| `greater_of` | The highest of the param blocks in `of`. `multiplier` defaults to 1 here and for the three below | `of` |
| `lesser_of` | The lowest of the blocks in `of` | `of` |
| `sum_of` | The blocks in `of` added up. A block meant to go negative needs `min: -1`, which turns its floor off | `of` |
| `product_of` | The blocks in `of` multiplied | `of` |
| `num_bonus_and_penalties_on_unit` | Sum of the unit's own bonus and penalty counts | — |

---

### D - Condition Type Reference

Conditions in a list must all hold. A list entry can also be `{"any_of": [...]}`, `{"all_of": [...]}` or `{"not": {...}}`, nested freely.

| Condition | Timing | `params` |
|---|---|---|
| `unit_initiates` | `static` | `{}` |
| `foe_initiates` | `static` | `{}` |
| `spaces_moved` | `static` | `{ "target": "self"\|"foe"\|"either"\|"initiator", "min_spaces": int }` |
| `ally_within_spaces` | `static` | `{ "check": "1_space"\|"2_spaces"\|"3_spaces"\|"3_rows_cols", "min_allies": int, "target": "self"\|"foe" }` |
| `foe_weapon_type` | `static` | `{ "types": list[str] }` |
| `foe_color` | `static` | `{ "colors": list[str] }` (`Color` names) |
| `bonus_penalty_total` | `static` | `{ "min_count": int, "include_foe": bool }` |
| `is_engaged` | `static` | `{}` |
| `foe_movement_type` | `static` | `{ "types": list[str] }` |
| `special_type` | `static` | `{ "types": list[str], "target": "self"\|"foe" }` |
| `special_accelerated` | `static` | `{ "target": "self"\|"foe" }` |
| `has_status` | `static` | `{ "status": str, "target": "self"\|"foe" }` |
| `status_count` | `static` | `{ "kind": "bonus"\|"penalty", "min_count": int, "target": "self"\|"foe" }` |
| `weapon_triangle` | `static` | `{ "state": "advantage"\|"disadvantage"\|"both_colorless" }` |
| `special_triggered` | `post_combat` | `{}` |
| `first_combat_of_turn` | `static` | `{ "target": "self"\|"foe" }` |
| `is_transformed` | `static` | `{ "target": "self"\|"foe" }` — reads `Unit.is_transformed` |
| `savior` | `static` | `{ "target": "self"\|"foe" }` — reads `Unit.is_savior` |
| `turn_window` | `static` | `{ "target": "self"\|"foe" }` — reads `Unit.turn_window_active`: the user says whether a skill's turn range ("turns 1–4") currently holds; the engine never counts turns |
| `style_enabled` | `static` | `{}` |
| `potent_patience` | `static` | `{ "spd_threshold": int }` |
| `visible_stat_check` | `static` | `{ "stat": str, "margin": int, "comparison": "greater_or_equal"\|"lesser_than" }` |
| `hp_above_pct` | `post_aoe` | `{ "unit": "self"\|"foe", "threshold": int }` |
| `hp_below_pct` | `post_aoe` | `{ "unit": "self"\|"foe", "threshold": int }` |
| `cbt_stat_check` | `post_combat_stats` | `{ "stat": str, "unit": "self"\|"foe", "margin": int, "comparison": "greater_or_equal"\|"lesser_than" }` |
| `cbt_stat_sum_check` | `post_combat_stats` | `{ "stats": list[str], "margin": int, "comparison": "greater_or_equal"\|"lesser_than" }` |
| `potent_spd_check` | `post_combat_stats` | `{ "spd_lower": int }` |
| `triggers_brave` | `post_strike_sequence` | `{ "target": "self"\|"foe" }` |
| `unit_attacked` | `post_combat` | `{}` |



