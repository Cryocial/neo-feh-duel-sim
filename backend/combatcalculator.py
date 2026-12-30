import math
from dataclasses import dataclass, field, replace
from typing import Literal

from .build import Unit, StatBlock, Status, DivineVein, cap_visible_stat
from .constants import (
    COMBAT_STATS,
    Color,
    EffectType,
    SpecialType,
    StrikeMatch,
    StrikeType,
    WeaponType,
)
from .effects import Effect, build_effect, EFFECT_LIST_MAP
from .conditions import Timing, Condition, check_condition, evaluate_now
from .jsonbootupstuff import BONUS_DATABASE, PENALTY_DATABASE

UnitRole = Literal["attacker", "defender"]
StrikeRole = Literal["striker", "target"]

EFFECT_LISTS = (
    "effects_AoE",
    "effects_combat_stats",
    "effects_strike_sequence",
    "effects_pre_combat",
    "effects_on_strike",
    "effects_after_combat",
)


@dataclass
class CombatantState:
    unit: Unit
    current_hp: int
    current_cooldown: int
    combat_stats: StatBlock | None = None
    phantom_bonus: StatBlock = field(default_factory=StatBlock)
    defensive_stat: Literal["defense", "res"] | None = None
    cd_start_of_cbt: int = 0
    hp_start_of_cbt: int = 0
    burn_taken: int = 0
    reflect_bucket: int = 0
    bonus_count: int = 0
    penalty_count: int = 0
    special_type: SpecialType = SpecialType.NONE
    special_denied: bool = False
    special_use_count: int = 0
    miracle_used: bool = False
    special_dr_count: dict[int, int] = field(default_factory=dict)
    twin_value: int = 0
    strike_count: int = 0
    has_entered_combat: bool = False
    is_initiator: bool = False
    triggers_brave: bool = False
    spaces_moved: int = 0
    style_enabled: bool = False
    nb_styles: int = 0
    active_ally_divine_vein: DivineVein | None = None
    visible_buffs: StatBlock = field(init=False)
    visible_debuffs: StatBlock = field(init=False)
    visible_stats: StatBlock = field(default_factory=StatBlock)
    visible_buffs_eff: StatBlock | None = None
    visible_debuffs_eff: StatBlock | None = None
    granted_great_talent: StatBlock = field(default_factory=StatBlock)
    effects_start_of_turn: list[Effect] = field(default_factory=list)
    granted_statuses: list = field(default_factory=list)
    effects_AoE: list[Effect] = field(default_factory=list)
    effects_combat_stats: list[Effect] = field(default_factory=list)
    effects_strike_sequence: list[Effect] = field(default_factory=list)
    effects_pre_combat: list[Effect] = field(default_factory=list)
    effects_on_strike: list[Effect] = field(default_factory=list)
    effects_after_combat: list[Effect] = field(default_factory=list)

    def __post_init__(self):
        self.visible_buffs = self.unit.visible_buffs
        self.visible_debuffs = self.unit.visible_debuffs

    def fill_visible_stats(self) -> None:
        """Stores the stat-screen values with this combat's grants, capped."""
        self.visible_stats = StatBlock(
            **{
                stat: cap_visible_stat(
                    stat,
                    self.unit.stat_before_bonuses(stat)
                    + getattr(self.granted_great_talent, stat)
                    + getattr(self.visible_buffs, stat)
                    - getattr(self.visible_debuffs, stat),
                )
                for stat in ("hp", *COMBAT_STATS)
            }
        )

    @property
    def great_talent_total(self) -> StatBlock:
        """What the unit brought into this combat plus what it gained here."""
        return self.unit.great_talent + self.granted_great_talent

    @property
    def statuses(self) -> list[Status]:
        """The statuses the unit brought into this combat plus the ones it was
        granted at start of turn."""
        return [*self.unit.active_statuses, *self.granted_statuses]

    def cbt_stat_with_phantom(self, name: str) -> int:
        """Combat stat plus Phantom (Spd/Res/Def) bonuses, for checks that are
        explicitly allowed to see Phantom — e.g. Dodge's Spd-diff DR.

        Follow-up eligibility and Potent triggers must NOT use this: they read
        combat_stats directly, since Phantom is defined to boost Spd checks
        without affecting whether a follow-up attack happens.
        """
        if self.combat_stats is None:
            raise RuntimeError(
                f"{self.unit.name}: combat_stats not initialized before Phantom check"
            )

        base = getattr(self.combat_stats, name)
        return base + getattr(self.phantom_bonus, name)


@dataclass
class Strike:
    striker: UnitRole
    target: UnitRole
    strike_type: StrikeType
    brave_second_hit: bool = False
    consecutive: bool = False
    potent_mult: float = 1.0


def _drop_float_error(value: float) -> float:
    """`value` without the error a float product carries, to use before rounding
    it to a whole number: 90 * 0.7 is 62.99999999999999 and must floor to 63,
    10 * (1 - 0.7) is 3.0000000000000004 and must round up to 3."""
    return round(value, 9)


def _base_combat_range(weapon_type: WeaponType) -> int:
    return (
        2
        if weapon_type
        in {WeaponType.BOW, WeaponType.DAGGER, WeaponType.TOME, WeaponType.STAFF}
        else 1
    )


def _distribute_effects(attacker: CombatantState, defender: CombatantState) -> None:
    for own, other in ((attacker, defender), (defender, attacker)):
        _distribute_from(own.unit.equipped_items, own, other)
        _distribute_from(own.statuses, own, other)
        if own.active_ally_divine_vein:
            _distribute_from([own.active_ally_divine_vein], own, other)
        for ally in own.unit.allies:
            _distribute_from(
                ally.equipped_items, own, other, ally.color,
                from_ally=True, giver=_giver_state(ally),
            )
        for e in own.unit.ally_effects:
            _add_to_bucket(own if e.applied_by == "ally" else other, replace(e))
        # Styles are a player-phase action: only the initiator's count.
        if own.is_initiator:
            own.nb_styles += sum(s.grants_style for s in own.unit.equipped_items)
            own.nb_styles += sum(s.grants_style for s in own.statuses)


def _distribute_from(
    sources, own, other, source_color=None, from_ally: bool = False, giver=None
):
    """Routes each source's effects. For the unit's own sources, target "self"
    lands on `own` and "foe" on `other`; support targets are skipped. With
    `from_ally`, the sources belong to an ally of `own`: target "ally" lands on
    `own` and "enemy" on `other`, tagged with the ally's `source_color`, and the
    ally's own "self" / "foe" effects are skipped. `giver` is that ally's state,
    for the conditions that check the ally itself and the skill's range."""
    for source in sources:
        for desc in source.effects:
            match desc["target"]:
                case "self":
                    if from_ally:
                        continue
                    applied_by = "self"
                    target = own
                case "foe":
                    if from_ally:
                        continue
                    applied_by = "foe"
                    target = other
                case "ally":
                    if not from_ally:
                        continue
                    applied_by = "ally"
                    target = own
                case "enemy":
                    if not from_ally:
                        continue
                    applied_by = "enemy"
                    target = other
                case _:
                    raise ValueError(f"Unknown target value {desc['target']}")
            effect = build_effect(
                desc, applied_by=applied_by, source_color=source_color, giver=giver
            )
            reach = desc.get("range", {})
            measured_to = own if reach.get("to", desc["target"]) == "ally" else other
            if giver is None or _in_range(reach, giver.unit, measured_to.unit):
                _add_to_bucket(target, effect)


def _in_range(reach: dict, giver: Unit, target: Unit) -> bool:
    """Whether an ally's effect reaches its target: "within 3 spaces of unit" is
    {"spaces": 3}, "within 3 rows or 3 columns centered on unit" {"rows_cols": 3},
    and some skills ask for both. No reach means anywhere on the map. A support the user added without placing
    both units counts as in range."""
    if giver.position is None or target.position is None:
        return True
    columns = abs(giver.position[0] - target.position[0])
    rows = abs(giver.position[1] - target.position[1])
    if "spaces" in reach and columns + rows > reach["spaces"]:
        return False
    return "rows_cols" not in reach or min(columns, rows) <= reach["rows_cols"] // 2


def _giver_state(ally: Unit) -> CombatantState:
    """A supporting ally as conditions see it: visible stats, HP and statuses.
    It isn't fighting, so it has no combat stats."""
    state = CombatantState(
        unit=ally,
        current_hp=ally.current_hp,
        current_cooldown=ally.max_cooldown - ally.pre_charge,
        bonus_count=sum(s.type == "bonus" for s in ally.active_statuses),
        penalty_count=sum(s.type == "penalty" for s in ally.active_statuses),
    )
    state.fill_visible_stats()
    return state


def _owner_and_opponent(effect: Effect, holder: CombatantState, foe: CombatantState):
    """The side whose skill produced `effect`, then the other. Conditions and
    formulas evaluate from the owner's view; "foe" / "enemy" effects were put
    in the holder's list by the opposing side."""
    if effect.applied_by in ("foe", "enemy"):
        return foe, holder
    return holder, foe


def _add_to_bucket(state: CombatantState, effect: Effect) -> None:
    list_name = EFFECT_LIST_MAP.get(effect.type)
    if list_name is None:
        raise KeyError(
            f"EffectType {effect.type} has no EFFECT_LIST_MAP entry — effect would be silently dropped"
        )
    getattr(state, list_name).append(effect)


def _evaluate_conditions_for_effect(
    effect: Effect,
    unit_state: CombatantState,
    foe_state: CombatantState,
    timing: Timing,
) -> tuple[bool, list[Condition]]:
    owner, opponent = _owner_and_opponent(effect, unit_state, foe_state)
    remaining = []
    for cond in effect.conditions:
        result = check_condition(cond, timing, owner, opponent)
        if result is False:
            return False, []
        if result is None:
            remaining.append(cond)
    return True, remaining


@dataclass
class CombatEngine:
    """
    The orchestrator for combat simulation.
    Handles the timeline of events from 'start of combat' to 'after combat'.
    """

    attacker: Unit
    defender: Unit
    attacker_divine_vein: DivineVein | None = None
    defender_divine_vein: DivineVein | None = None
    combatant_states: dict[UnitRole, CombatantState] = field(init=False)
    combat_range: int = field(init=False, default=0)

    # ── Simulation entry point ───────────────────────────────────────────────────

    def simulate(self) -> dict[str, int]:
        """Runs the full combat simulation following a 10-step timeline."""
        self.combatant_states = {
            "attacker": CombatantState(
                unit=self.attacker,
                current_hp=self.attacker.current_hp,
                current_cooldown=self.attacker.max_cooldown - self.attacker.pre_charge,
                is_initiator=True,
                style_enabled=self.attacker.style_enabled,
                spaces_moved=self.attacker.spaces_moved,
                active_ally_divine_vein=self.attacker_divine_vein,
                special_type=SpecialType.NONE
                if self.attacker.special is None
                else self.attacker.special.special_type,
            ),
            "defender": CombatantState(
                unit=self.defender,
                current_hp=self.defender.current_hp,
                current_cooldown=self.defender.max_cooldown - self.defender.pre_charge,
                is_initiator=False,
                style_enabled=self.defender.style_enabled,
                active_ally_divine_vein=self.defender_divine_vein,
                special_type=SpecialType.NONE
                if self.defender.special is None
                else self.defender.special.special_type,
            ),
        }
        self._initialize()

        self._compute_counts()

        _distribute_effects(
            self.combatant_states["attacker"], self.combatant_states["defender"]
        )
        for state in self.combatant_states.values():
            state.effects_after_combat.sort(key=self._great_talent_cap)

        self._evaluate_conditions("static")

        self._apply_feud()

        self._range_calculation()

        self._resolve_aoe()

        self._evaluate_conditions("post_aoe")

        self._apply_feud()

        self._combat_stat_calculations()

        self._evaluate_conditions("post_combat_stats")

        strike_sequence = self._determine_strike_sequence()

        self._evaluate_conditions("post_strike_sequence")

        self._resolve_combat(strike_sequence)

        self._evaluate_conditions("post_combat")

        self._resolve_after_combat()

        return {
            "attacker_final_hp": self.combatant_states["attacker"].current_hp,
            "defender_final_hp": self.combatant_states["defender"].current_hp,
        }

    # ── Start of turn ────────────────────────────────────────────────────────────

    def _initialize(self):
        """Grants visible stats and statuses at start of turn (Hone, Ploy, etc.).

        Start-of-turn skills activate simultaneously, so every condition is
        checked before any grant lands: Ploy compares Res without the Res
        buffs or penalties granted on the same turn. Grants are written
        per-combat onto CombatantState, never mutating the Unit, so repeated
        simulate() calls stay isolated.
        """
        for role, foe_role in (("attacker", "defender"), ("defender", "attacker")):
            state = self.combatant_states[role]
            foe = self.combatant_states[foe_role]
            for skill in state.unit.equipped_items:
                for desc in skill.effects:
                    if desc.get("effect") not in (
                        "GRANT_VISIBLE_BUFF",
                        "INFLICT_VISIBLE_DEBUFF",
                        "GRANT_STATUS",
                        "GRANT_GREAT_TALENT",
                    ):
                        continue
                    match desc["target"]:
                        case "self":
                            applied_by = "self"
                            target = state
                        case "foe":
                            applied_by = "foe"
                            target = foe
                        case _:
                            continue
                    effect = build_effect(desc, applied_by=applied_by)
                    target.effects_start_of_turn.append(effect)

        for state in self.combatant_states.values():
            state.fill_visible_stats()

        activated = []
        for role, foe_role in (("attacker", "defender"), ("defender", "attacker")):
            state = self.combatant_states[role]
            foe = self.combatant_states[foe_role]
            for effect in state.effects_start_of_turn:
                owner, opponent = _owner_and_opponent(effect, state, foe)
                if self._start_of_turn_conditions_pass(effect, owner, opponent):
                    activated.append((effect, state))

        activated.sort(key=lambda grant: self._great_talent_cap(grant[0]))
        for effect, state in activated:
            self._apply_grant(effect, state)

        for state in self.combatant_states.values():
            state.fill_visible_stats()

    def _start_of_turn_conditions_pass(self, effect, owner, opponent) -> bool:
        """Evaluates a start-of-turn effect's conditions (all must hold)."""
        return all(evaluate_now(cond, owner, opponent) for cond in effect.conditions)

    def _apply_grant(self, effect, target_state):
        """Applies a single start-of-turn effect to the target. Visible buffs and
        debuffs don't stack: the highest wins per stat."""
        if effect.type == EffectType.GRANT_VISIBLE_BUFF:
            target_state.visible_buffs = replace(
                target_state.visible_buffs,
                **{
                    stat: max(getattr(target_state.visible_buffs, stat), amount)
                    for stat, amount in effect.params["stats"].items()
                },
            )
        elif effect.type == EffectType.INFLICT_VISIBLE_DEBUFF:
            target_state.visible_debuffs = replace(
                target_state.visible_debuffs,
                **{
                    stat: max(getattr(target_state.visible_debuffs, stat), amount)
                    for stat, amount in effect.params["stats"].items()
                },
            )
        elif effect.type == EffectType.GRANT_GREAT_TALENT:
            self._grant_great_talent(target_state, effect.params)
        elif effect.type == EffectType.GRANT_STATUS:
            name = effect.params["status"]
            status = BONUS_DATABASE.get(name) or PENALTY_DATABASE.get(name)
            if status is None:
                raise KeyError(
                    f"GRANT_STATUS references unknown status '{name}' — not in BONUS/PENALTY_DATABASE"
                )
            already_have = any(s.name == status.name for s in target_state.statuses)
            if not already_have:
                target_state.granted_statuses.append(status)

    def _grant_great_talent(self, state: CombatantState, params: dict) -> None:
        """Raises the unit's Great Talent per stat toward the effect's `max`.
        Never lowers it and never pushes past the cap, so a unit already above
        this skill's cap (from a more generous source) is left alone. No `max`
        means uncapped; the visible cap still applies to the stat itself.
        """
        cap = params.get("max")
        total = state.great_talent_total
        updates = {}
        for stat, amount in params["stats"].items():
            have = getattr(total, stat)
            target = have + amount if cap is None else min(have + amount, cap)
            if target > have:
                updates[stat] = getattr(state.granted_great_talent, stat) + (target - have)
        if updates:
            state.granted_great_talent = replace(state.granted_great_talent, **updates)

    @staticmethod
    def _great_talent_cap(effect: Effect) -> float:
        """Sort key: Great Talent grants apply from the lowest cap to the highest,
        so the slots they are in don't matter. Uncapped goes last."""
        return effect.params.get("max", math.inf)

    def _compute_counts(self):
        """Counts the bonus and penalty statuses on each unit. Visible buffs and
        debuffs are not statuses and don't count."""
        for role in ("attacker", "defender"):
            state = self.combatant_states[role]
            bonuses = penalties = 0
            for status in state.statuses:
                if status.type == "bonus":
                    bonuses += 1
                else:
                    penalties += 1
            state.bonus_count = bonuses
            state.penalty_count = penalties

    # ── Condition evaluation ─────────────────────────────────────────────────────

    def _evaluate_conditions(self, timing: Timing) -> None:
        for role, foe_role in (("attacker", "defender"), ("defender", "attacker")):
            state = self.combatant_states[role]
            foe_state = self.combatant_states[foe_role]
            for list_name in EFFECT_LISTS:
                updated_conditions = []
                for effect in getattr(state, list_name):
                    keep, remaining_conditions = _evaluate_conditions_for_effect(
                        effect, state, foe_state, timing
                    )
                    if keep:
                        effect.conditions = remaining_conditions
                        updated_conditions.append(effect)
                setattr(state, list_name, updated_conditions)

    def _apply_feud(self):
        """FEUD sits on the unit whose allies' skills are disabled, the way
        FU_DENY sits on the unit that can't follow up. It strips "ally" effects
        on that unit and the "enemy" effects those allies put on the foe.

        Blue Feud 3: "disables skills of all blue foes, excluding foe in
        combat. If in combat against a blue foe, disables skills of all foes,
        excluding foe in combat." So with `colors` an ally is disabled if its
        own colour is listed, or every ally is if the unit itself is of a
        listed colour. Without `colors`, every ally. A Feud whose conditions
        haven't resolved yet does nothing, which is why this runs after each
        early condition pass.
        """
        for role, foe_role in (("attacker", "defender"), ("defender", "attacker")):
            state = self.combatant_states[role]
            foe = self.combatant_states[foe_role]
            feuds = [
                e for e in state.effects_combat_stats
                if e.type is EffectType.FEUD and not e.conditions
            ]
            if not feuds:
                continue

            every_ally = False
            listed: set[str] = set()
            for feud in feuds:
                colors = feud.params.get("colors")
                if colors is None or state.unit.color.name in colors:
                    every_ally = True
                    break
                listed.update(colors)

            def disabled(effect):
                return every_ally or (
                    effect.source_color is not None and effect.source_color.name in listed
                )

            for name in EFFECT_LISTS:
                setattr(state, name, [
                    e for e in getattr(state, name)
                    if not (e.applied_by == "ally" and disabled(e))
                ])
                setattr(foe, name, [
                    e for e in getattr(foe, name)
                    if not (e.applied_by == "enemy" and disabled(e))
                ])

    # ── Combat Range calculation ─────────────────────────────────────────────────

    def _range_calculation(self):
        """Determines the distance this combat happens at: the attacker's base
        weapon range, overridden by a RANGE_EXTENSION from the attacker's own
        style, if any (only the initiator's engagement range matters here).
        """
        self.combat_range = _base_combat_range(self.attacker.weapon_type)

        atk_state = self.combatant_states["attacker"]
        for effect in atk_state.effects_combat_stats:
            if effect.type != EffectType.RANGE_EXTENSION:
                continue
            min_range = effect.params["min"]
            max_range = effect.params["max"]
            chosen = self.attacker.chosen_range
            if min_range == max_range:
                self.combat_range = min_range
            elif chosen is None or not min_range <= chosen <= max_range:
                raise ValueError(
                    f"{self.attacker.name}: style allows range {min_range}-{max_range}, "
                    f"chosen_range must be set within it (got {chosen})"
                )
            else:
                self.combat_range = chosen
            break

    # ── Area of effect specials ──────────────────────────────────────────────────

    def _resolve_aoe(self):
        """Processes effects_AoE. Only the initiator can trigger an AoE special."""
        state = self.combatant_states["attacker"]
        foe_state = self.combatant_states["defender"]

        pulse = sum(
            self._resolve_formula(e.params, state, foe_state)
            for e in state.effects_AoE
            if e.type == EffectType.PULSE_AOE
        )
        state.current_cooldown = max(0, state.current_cooldown - max(0, pulse))

        trigger = next(
            (e for e in state.effects_AoE if e.type == EffectType.TRIGGER_AOE), None
        )
        if trigger is None:
            return

        state.special_denied = state.special_type == SpecialType.AOE and any(
            e.type == EffectType.TRIGGER_AOE_NEUT for e in state.effects_AoE
        )
        if state.special_denied or state.current_cooldown > 0:
            return

        has_hexblade_aoe = any(
            e.type == EffectType.HEXBLADE_AOE for e in state.effects_AoE
        ) and not any(
            e.type == EffectType.HEXBLADE_AOE_NEUT for e in foe_state.effects_AoE
        )
        if has_hexblade_aoe:
            visible_def = min(
                foe_state.visible_stats.defense,
                foe_state.visible_stats.res,
            )
        else:
            visible_def = (
                foe_state.visible_stats.defense
                if state.unit.is_physical()
                else foe_state.visible_stats.res
            )

        coefficient = trigger.params["coefficient"]
        visible_atk = state.visible_stats.atk
        damage = max(0, math.floor(coefficient * (visible_atk - visible_def)))

        for e in state.effects_AoE:
            if e.type == EffectType.FLAT_DAMAGE_AOE:
                damage += self._resolve_formula(e.params, state, foe_state)

        perc_dr = 0.0
        for e in foe_state.effects_AoE:
            if e.type == EffectType.PERC_DR_AOE:
                dr_val = self._resolve_formula(e.params, foe_state, state) / 100.0
                perc_dr = 1.0 - ((1.0 - perc_dr) * (1.0 - dr_val))

        damage = math.ceil(_drop_float_error(damage * (1.0 - perc_dr)))

        flat_dr = sum(
            self._resolve_formula(e.params, foe_state, state)
            for e in foe_state.effects_AoE
            if e.type == EffectType.FLAT_DR_AOE
        )
        damage = max(0, damage - flat_dr)

        foe_state.current_hp = max(1, foe_state.current_hp - damage)
        state.special_use_count += 1
        state.current_cooldown = state.unit.max_cooldown

    # ── Combat stats calculation ─────────────────────────────────────────────────

    def _combat_stat_calculations(self):
        """Calculates combat stats incorporating STAT_BOOST and STAT_DAUNT effects."""
        atk_state = self.combatant_states["attacker"]
        def_state = self.combatant_states["defender"]

        for state in (atk_state, def_state):
            bonuses_neutralized = {
                stat
                for e in state.effects_combat_stats
                if e.type is EffectType.BONUS_NEUT
                for stat in e.params["stats"]
            }
            penalties_neutralized = {
                stat
                for e in state.effects_combat_stats
                if e.type is EffectType.PENALTY_NEUT
                for stat in e.params["stats"]
            }
            state.visible_buffs_eff = replace(
                state.visible_buffs, **dict.fromkeys(bonuses_neutralized, 0)
            )
            state.visible_debuffs_eff = replace(
                state.visible_debuffs, **dict.fromkeys(penalties_neutralized, 0)
            )
            # Lull and Neutralize Penalties are in-combat swings: buff - buff_eff
            # is the neutralized part (6 - 0 = 6 under Lull, 6 - 6 = 0 without),
            # taken in full even where the 99 cap hid it on the stat screen.
            state.combat_stats = replace(
                state.visible_stats,
                **{
                    stat: getattr(state.visible_stats, stat)
                    - (getattr(state.visible_buffs, stat) - getattr(state.visible_buffs_eff, stat))
                    + (getattr(state.visible_debuffs, stat) - getattr(state.visible_debuffs_eff, stat))
                    for stat in COMBAT_STATS
                },
            )

        # Apply in-combat STAT_BOOST / STAT_DAUNT effects.
        # These live in effects_combat_stats and were previously never applied.
        for state, foe in ((atk_state, def_state), (def_state, atk_state)):
            for effect in state.effects_combat_stats:
                if effect.type not in (EffectType.STAT_BOOST, EffectType.STAT_DAUNT):
                    continue

                owner, opponent = _owner_and_opponent(effect, state, foe)

                magnitude = self._resolve_formula(effect.params, owner, opponent)
                if effect.type == EffectType.STAT_DAUNT:
                    magnitude = -abs(magnitude)

                stats = effect.params["stats"]
                updates = {s: getattr(state.combat_stats, s) + magnitude for s in stats}
                state.combat_stats = replace(state.combat_stats, **updates)

        for state in (atk_state, def_state):
            deltas = self._doubler_deltas(state)
            state.combat_stats = replace(
                state.combat_stats,
                **{s: getattr(state.combat_stats, s) + d for s, d in deltas.items() if d},
            )

        # Apply PHANTOM_STAT effects. These accumulate into phantom_bonus
        # instead of combat_stats, so it wont apply to normal follow ups and etc.
        for state, foe in ((atk_state, def_state), (def_state, atk_state)):
            for effect in state.effects_combat_stats:
                if effect.type != EffectType.PHANTOM_STAT:
                    continue

                owner, opponent = _owner_and_opponent(effect, state, foe)

                magnitude = self._resolve_formula(effect.params, owner, opponent)
                stats = effect.params["stats"]
                updates = {
                    s: getattr(state.phantom_bonus, s) + magnitude for s in stats
                }
                state.phantom_bonus = replace(state.phantom_bonus, **updates)

    # ── Strike sequence calculation ──────────────────────────────────────────────

    def _doubler_deltas(self, state: CombatantState) -> dict[str, int]:
        """Per-stat combat-stat change from BONUS_DOUBLER, FRINGE_BONUS,
        PENALTY_DOUBLER and SABOTAGE."""
        unit = state.unit
        has_allies = unit.allies_within_2_spaces > 0
        deltas = {s: 0 for s in COMBAT_STATS}
        buffs, debuffs = state.visible_buffs_eff, state.visible_debuffs_eff
        for effect in state.effects_combat_stats:
            stats = effect.params.get("stats", COMBAT_STATS)
            if effect.type is EffectType.BONUS_DOUBLER:
                for s in stats:
                    deltas[s] += getattr(buffs, s)
            elif effect.type is EffectType.FRINGE_BONUS:
                for s in stats:
                    ally = getattr(unit.ally_bonuses_within_2_spaces, s) if has_allies else 0
                    deltas[s] += max(getattr(buffs, s), ally)
            elif effect.type is EffectType.PENALTY_DOUBLER:
                for s in stats:
                    deltas[s] -= getattr(debuffs, s)
            elif effect.type is EffectType.SABOTAGE:
                for s in stats:
                    ally = getattr(unit.ally_penalties_within_2_spaces, s) if has_allies else 0
                    deltas[s] -= max(getattr(debuffs, s), ally)
        return deltas

    def _determine_strike_sequence(self) -> list[Strike]:
        """Calculates the combat sequence using effects_strike_sequence instead of keywords."""
        atk_state = self.combatant_states["attacker"]
        def_state = self.combatant_states["defender"]

        spd_diff = atk_state.combat_stats.spd - def_state.combat_stats.spd

        atk_off_frozen = sum(
            self._resolve_formula(e.params, atk_state, def_state)
            for e in atk_state.effects_strike_sequence
            if e.type == EffectType.OFF_FROZEN
        )  # easier FU for attacker granted in attacker list

        atk_def_frozen = sum(
            self._resolve_formula(e.params, atk_state, def_state)
            for e in atk_state.effects_strike_sequence
            if e.type == EffectType.DEF_FROZEN
        )  # harder FU for attacker inflicted in attacker list

        def_off_frozen = sum(
            self._resolve_formula(e.params, def_state, atk_state)
            for e in def_state.effects_strike_sequence
            if e.type == EffectType.OFF_FROZEN
        )  # easier FU for defender granted in defender list

        def_def_frozen = sum(
            self._resolve_formula(e.params, def_state, atk_state)
            for e in def_state.effects_strike_sequence
            if e.type == EffectType.DEF_FROZEN
        )  # harder FU for attacker inflicted in defender list

        attacker_spd_check = 1 if spd_diff >= 5 - atk_off_frozen + atk_def_frozen else 0
        defender_spd_check = (
            1 if -spd_diff >= 5 - def_off_frozen + def_def_frozen else 0
        )

        nb_attacker_GFU = sum(
            1 for e in atk_state.effects_strike_sequence if e.type == EffectType.GFU
        )
        nb_defender_GFU = sum(
            1 for e in def_state.effects_strike_sequence if e.type == EffectType.GFU
        )

        nb_attacker_FU_denial = sum(
            1 for e in def_state.effects_strike_sequence if e.type == EffectType.FU_DENY
        )
        nb_defender_FU_denial = sum(
            1 for e in atk_state.effects_strike_sequence if e.type == EffectType.FU_DENY
        )

        attacker_OFF_NFU = (
            1
            if any(
                e.type == EffectType.OFF_NFU for e in atk_state.effects_strike_sequence
            )
            else 0
        )
        attacker_DEF_NFU = (
            1
            if any(
                e.type == EffectType.DEF_NFU for e in atk_state.effects_strike_sequence
            )
            else 0
        )
        defender_OFF_NFU = (
            1
            if any(
                e.type == EffectType.OFF_NFU for e in def_state.effects_strike_sequence
            )
            else 0
        )
        defender_DEF_NFU = (
            1
            if any(
                e.type == EffectType.DEF_NFU for e in def_state.effects_strike_sequence
            )
            else 0
        )

        attacker_FU = (
            nb_attacker_GFU * (1 - defender_DEF_NFU)
            - nb_defender_FU_denial * (1 - attacker_OFF_NFU)
            + attacker_spd_check
        )
        defender_FU = (
            nb_defender_GFU * (1 - attacker_DEF_NFU)
            - nb_attacker_FU_denial * (1 - defender_OFF_NFU)
            + defender_spd_check
        )

        atk_state.triggers_brave = any(
            e.type == EffectType.BRAVE for e in atk_state.effects_strike_sequence
        )
        def_state.triggers_brave = any(
            e.type == EffectType.BRAVE for e in def_state.effects_strike_sequence
        )

        attacker_potent_mult = self._potent_active(
            atk_state.effects_strike_sequence,
            made_fu=attacker_FU > 0,
            triggers_brave=atk_state.triggers_brave,
        )
        defender_potent_mult = self._potent_active(
            def_state.effects_strike_sequence,
            made_fu=defender_FU > 0,
            triggers_brave=def_state.triggers_brave,
        )

        attacker_potent = attacker_potent_mult is not None
        defender_potent = defender_potent_mult is not None

        attacker_first = [Strike("attacker", "defender", StrikeType.FIRST)]
        if atk_state.triggers_brave:
            attacker_first.append(
                Strike(
                    "attacker",
                    "defender",
                    StrikeType.FIRST,
                    brave_second_hit=True,
                    consecutive=True,
                )
            )

        defender_first = [Strike("defender", "attacker", StrikeType.FIRST)]
        if def_state.triggers_brave:
            defender_first.append(
                Strike(
                    "defender",
                    "attacker",
                    StrikeType.FIRST,
                    brave_second_hit=True,
                    consecutive=True,
                )
            )

        attacker_followups = []
        if attacker_FU > 0:
            attacker_followups.append(
                Strike("attacker", "defender", StrikeType.FOLLOW_UP)
            )
            if atk_state.triggers_brave:
                attacker_followups.append(
                    Strike(
                        "attacker",
                        "defender",
                        StrikeType.FOLLOW_UP,
                        brave_second_hit=True,
                        consecutive=True,
                    )
                )
        if attacker_potent:
            attacker_followups.append(
                Strike(
                    "attacker",
                    "defender",
                    StrikeType.POTENT,
                    consecutive=True,
                    potent_mult=attacker_potent_mult,
                )
            )

        defender_followups = []
        if defender_FU > 0:
            defender_followups.append(
                Strike("defender", "attacker", StrikeType.FOLLOW_UP)
            )
            if def_state.triggers_brave:
                defender_followups.append(
                    Strike(
                        "defender",
                        "attacker",
                        StrikeType.FOLLOW_UP,
                        brave_second_hit=True,
                        consecutive=True,
                    )
                )
        if defender_potent:
            defender_followups.append(
                Strike(
                    "defender",
                    "attacker",
                    StrikeType.POTENT,
                    consecutive=True,
                    potent_mult=defender_potent_mult,
                )
            )

        defender_range = _base_combat_range(def_state.unit.weapon_type)
        defender_counterattack = self.combat_range == defender_range or any(
            e.type == EffectType.COUNTERATTACK
            for e in def_state.effects_strike_sequence
        )

        defender_flash = any(
            e.type == EffectType.FLASH for e in def_state.effects_strike_sequence
        )
        defender_flash_neut = any(
            e.type == EffectType.FLASH_NEUT for e in def_state.effects_strike_sequence
        )

        if not defender_counterattack or (defender_flash and not defender_flash_neut):
            defender_first = []
            defender_followups = []

        defender_vantage = any(
            e.type == EffectType.VANTAGE for e in def_state.effects_strike_sequence
        )
        if defender_vantage:
            defender_vantage = not any(
                e.type == EffectType.VANTAGE_NEUT
                for e in atk_state.effects_strike_sequence
            )

        # Desperation lands a side's follow-ups right after its own first strikes;
        # otherwise follow-ups queue after both sides' first strikes, same order.
        # Vantage only decides which side goes first.
        sides = [
            (defender_first, defender_followups, self._has_desperation(def_state, atk_state)),
            (attacker_first, attacker_followups, self._has_desperation(atk_state, def_state)),
        ]
        if not defender_vantage:
            sides.reverse()

        strike_sequence, deferred = [], []
        for first, followups, desperation in sides:
            strike_sequence += first
            if desperation:
                strike_sequence += followups
            else:
                deferred += followups
        strike_sequence += deferred

        for i in range(1, len(strike_sequence)):
            strike_sequence[i].consecutive = (
                strike_sequence[i].striker == strike_sequence[i - 1].striker
            )

        return strike_sequence

    def _potent_active(self, effects, made_fu, triggers_brave):
        """Highest Potent multiplier among POTENT effects still in the strike
        sequence (their spd/patience condition already passed in the condition
        phase, so no spd check here). Returns None if none present.
        'Highest value applied; does not stack.'"""
        best = None
        for e in effects:
            if e.type != EffectType.POTENT:
                continue
            if (triggers_brave or made_fu) and "damage_pct_if_fu" in e.params:
                pct = e.params["damage_pct_if_fu"]
            else:
                pct = e.params["damage_pct"]
            mult = pct / 100
            best = mult if best is None else max(best, mult)
        return best

    def _has_desperation(self, own, foe):
        return any(
            e.type == EffectType.DESPERATION for e in own.effects_strike_sequence
        ) and not any(
            e.type == EffectType.DESPERATION_NEUT for e in foe.effects_strike_sequence
        )

    # ── Combat phase and mechanics ───────────────────────────────────────────────

    def _resolve_combat(self, strike_sequence: list[Strike]) -> None:
        """Runs the combat itself: the one-off effects that fill CombatantState
        fields read later, then the strike loop.

        cd_start_of_cbt is captured first: it is a snapshot of the cooldown as
        combat opens, read by PULSE effects capped on it.
        """
        for state in self.combatant_states.values():
            state.cd_start_of_cbt = state.current_cooldown
            state.hp_start_of_cbt = state.current_hp

        self._resolve_pre_combat()

        self._apply_twin_effects()

        self._apply_special_denial()

        self.combatant_states[
            "defender"
        ].defensive_stat = self._determine_defensive_stat(
            striker_state=self.combatant_states["attacker"],
            target_state=self.combatant_states["defender"],
        )
        self.combatant_states[
            "attacker"
        ].defensive_stat = self._determine_defensive_stat(
            striker_state=self.combatant_states["defender"],
            target_state=self.combatant_states["attacker"],
        )

        while (
            len(strike_sequence) > 0
            and self.combatant_states["attacker"].current_hp > 0
            and self.combatant_states["defender"].current_hp > 0
        ):
            strike = strike_sequence.pop(0)
            self._process_strike(strike)

    def _resolve_pre_combat(self):
        """Processes BURN_DAMAGE, then BURN_HEAL.

        Burn damage and AoE damage are distinct: burn lands here, after every
        condition pass, so it never moves an HP check, while AoE damage
        (TRIGGER_AOE) landed back in _resolve_aoe, before the start-of-combat
        snapshot, and does. That is why burn_taken counts only what this phase
        took.
        """
        atk_state = self.combatant_states["attacker"]
        def_state = self.combatant_states["defender"]
        sides = (
            ("attacker", atk_state, def_state),
            ("defender", def_state, atk_state),
        )

        # Both sums resolve before either lands, so neither sees the other's damage.
        burn = {
            role: sum(
                self._resolve_formula(e.params, state, foe)
                for e in state.effects_pre_combat
                if e.type == EffectType.BURN_DAMAGE
            )
            for role, state, foe in sides
        }
        for role, state, _ in sides:
            before = state.current_hp
            if burn[role] > 0:
                state.current_hp = max(1, state.current_hp - burn[role])
            state.burn_taken = before - state.current_hp

        for role, state, foe in sides:
            # Pre-combat heals don't stack: only the highest source applies. A
            # heal that also restores burn damage reads it through the burn_taken
            # formula, as part of its own value, never on top of another source.
            heal = max(
                (
                    self._resolve_formula(e.params, state, foe)
                    for e in state.effects_pre_combat
                    if e.type == EffectType.BURN_HEAL
                ),
                default=0,
            )
            self._apply_healing(role, heal, phase="in_combat")

    def _apply_twin_effects(self):
        """Apply twin effect if needed."""
        for state in self.combatant_states.values():
            for effect in state.effects_pre_combat:
                if effect.type != EffectType.TWIN:
                    continue
                value = effect.params["value"]
                if value == -1:
                    state.twin_value = -1
                    break
                else:
                    state.twin_value = max(state.twin_value, value)

    def _apply_special_denial(self):
        """Deny a unit's special when a SPECIAL_TRIGGER_NEUT effect in its own
        list covers that special's type. The JSON key is the type's own name in
        lowercase ("off", "def").
        """
        for state in self.combatant_states.values():
            for effect in state.effects_pre_combat:
                if effect.type != EffectType.SPECIAL_TRIGGER_NEUT:
                    continue
                state.special_denied = (
                    state.special_denied
                    or state.special_type == SpecialType.OFF
                    and effect.params.get("off", False)
                    or state.special_type == SpecialType.DEF
                    and effect.params.get("def", False)
                    or state.special_type == SpecialType.MIRACLE
                    and effect.params.get("def", False)
                )

    def _determine_defensive_stat(
        self, striker_state: CombatantState, target_state: CombatantState
    ) -> Literal["defense", "res"]:
        """Checks for Hexblade/Adaptive effects and returns the correct targeted stat."""
        target_stat = "defense" if striker_state.unit.is_physical() else "res"
        has_hexblade = any(
            e.type == EffectType.HEXBLADE_STRIKE
            for e in striker_state.effects_pre_combat
        ) and not any(
            e.type == EffectType.NEUT_HEXBLADE_STRIKE
            for e in target_state.effects_pre_combat
        )

        if has_hexblade:
            if target_state.combat_stats.res < target_state.combat_stats.defense:
                target_stat = "res"
            else:
                target_stat = "defense"

        return target_stat

    def _process_strike(self, strike: Strike):
        """Fully data-driven strike processing via effects_on_strike."""
        striker_state = self.combatant_states[strike.striker]
        target_state = self.combatant_states[strike.target]
        striker_state.strike_count += 1

        initial_use_count = target_state.special_use_count

        raw_atk = striker_state.combat_stats.atk
        defensive_stat = getattr(target_state.combat_stats, target_state.defensive_stat)

        for role, unit_state, foe_state in (
            ("striker", striker_state, target_state),
            ("target", target_state, striker_state),
        ):
            total_pulse = 0
            for e in unit_state.effects_on_strike:
                if (
                    e.type == EffectType.PULSE_STRIKE
                    and self._attacker_matches(role, e)
                    and self._strike_matches(strike, role, e.params)
                ):
                    pulse = self._resolve_formula(e.params, unit_state, foe_state)
                    if e.params.get("cap_cd_start_of_cbt", False):
                        pulse = min(pulse, unit_state.cd_start_of_cbt)
                    total_pulse += pulse

            total_scowl = sum(
                self._resolve_formula(e.params, unit_state, foe_state)
                for e in unit_state.effects_on_strike
                if e.type == EffectType.SCOWL_STRIKE
                and self._attacker_matches(role, e)
                and self._strike_matches(strike, role, e.params)
            )

            new_cooldown = max(
                0, unit_state.current_cooldown - total_pulse + total_scowl
            )
            if total_scowl:
                # "Cannot exceed the foe's maximum Special cooldown."
                new_cooldown = min(
                    new_cooldown,
                    max(unit_state.unit.max_cooldown, unit_state.current_cooldown),
                )
            unit_state.current_cooldown = new_cooldown

        striker_special_ready = (
            striker_state.special_type is not SpecialType.NONE
            and striker_state.current_cooldown <= 0
        )
        target_special_ready = (
            target_state.special_type is not SpecialType.NONE
            and target_state.current_cooldown <= 0
        )

        striker_special_triggers = (
            striker_special_ready
            and striker_state.special_type == SpecialType.OFF
            and not striker_state.special_denied
        )
        target_special_triggers = (
            target_special_ready
            and target_state.special_type == SpecialType.DEF
            and not target_state.special_denied
        )
        target_miracle_triggers = (
            target_special_ready
            and target_state.special_type == SpecialType.MIRACLE
            and not target_state.special_denied
        )

        striker_special_used = striker_state.special_use_count > 0
        target_special_used = target_state.special_use_count > 0

        wta_percent = self._get_wta_percent(striker_state, target_state)
        is_effective = any(
            e.type == EffectType.EFFECTIVE
            and self._effective_against(e, target_state)
            and self._strike_matches(
                strike,
                "striker",
                e.params,
                striker_special_ready=striker_special_ready,
                target_special_ready=target_special_ready,
                striker_special_triggers=striker_special_triggers,
                target_special_triggers=target_special_triggers,
                striker_special_used=striker_special_used,
                target_special_used=target_special_used,
            )
            for e in striker_state.effects_on_strike
        )
        if is_effective:
            raw_atk = math.trunc(raw_atk * 1.5)

        # The triangle's share of Atk is truncated toward zero on its own, then
        # added: at -20%, 33 Atk loses trunc(6.6) = 6 and strikes with 27, where
        # trunc(33 × 0.8) would give 26. Atk × percent is a whole number, so
        # dividing it by 100 lands on the right side of every integer, which a
        # float multiplier does not: 45 × 1.4 is 62.99999999999999.
        modified_atk = raw_atk + math.trunc(raw_atk * wta_percent / 100)
        base_damage = max(0, modified_atk - defensive_stat)

        # Reflected damage (REFLEX / BRIAR) is spent on the unit's next strike.
        true_damage = striker_state.reflect_bucket
        striker_state.reflect_bucket = 0
        for effect in striker_state.effects_on_strike:
            if effect.type == EffectType.FLAT_DAMAGE_STRIKE and self._strike_matches(
                strike,
                "striker",
                effect.params,
                striker_special_ready=striker_special_ready,
                target_special_ready=target_special_ready,
                striker_special_triggers=striker_special_triggers,
                target_special_triggers=target_special_triggers,
                striker_special_used=striker_special_used,
                target_special_used=target_special_used,
            ):
                true_damage += self._resolve_formula(
                    effect.params, striker_state, target_state
                )

        final_damage = base_damage + true_damage
        if striker_state.unit.weapon_type is WeaponType.STAFF:
            if not self._staff_full_damage(striker_state):
                final_damage = math.trunc(final_damage * 0.5)
        pre_mitigation_damage = final_damage

        pierce_mult = 1.0
        for effect in striker_state.effects_on_strike:
            if effect.type == EffectType.DR_PIERCE and self._strike_matches(
                strike,
                "striker",
                effect.params,
                striker_special_ready=striker_special_ready,
                target_special_ready=target_special_ready,
                striker_special_triggers=striker_special_triggers,
                target_special_triggers=target_special_triggers,
                striker_special_used=striker_special_used,
                target_special_used=target_special_used,
            ):
                pierce_value = effect.params["value"]
                if isinstance(pierce_value, dict):
                    pierce_value = self._resolve_formula(
                        pierce_value, striker_state, target_state
                    )
                pierce_value /= 100.0
                pierce_mult *= 1.0 - pierce_value

        perc_dr = 0.0
        unpierceable_dr = 0.0
        for effect in target_state.effects_on_strike:
            if effect.type == EffectType.PERC_DR_STRIKE and self._strike_matches(
                strike,
                "target",
                effect.params,
                striker_special_ready=striker_special_ready,
                target_special_ready=target_special_ready,
                striker_special_triggers=striker_special_triggers,
                target_special_triggers=target_special_triggers,
                striker_special_used=striker_special_used,
                target_special_used=target_special_used,
            ):
                piercable = effect.params["piercable"]
                if piercable:
                    can_trigger = True
                else:
                    trigger_count = target_state.special_dr_count.get(id(effect), 0)
                    max_triggers = effect.params.get("max_triggers", -1)
                    max_triggers = (
                        -1
                        if (max_triggers == -1 or target_state.twin_value == -1)
                        else max(max_triggers, target_state.twin_value)
                    )
                    can_trigger = max_triggers == -1 or trigger_count < max_triggers

                if can_trigger:
                    dr_val = (
                        self._resolve_formula(
                            effect.params, target_state, striker_state
                        )
                        / 100.0
                    )
                    if piercable:
                        dr_val *= pierce_mult
                        perc_dr = 1.0 - ((1.0 - perc_dr) * (1.0 - dr_val))
                    else:
                        unpierceable_dr = 1.0 - (
                            (1.0 - unpierceable_dr) * (1.0 - dr_val)
                        )
                        target_state.special_dr_count[id(effect)] = trigger_count + 1

        effective_dr = 1.0 - ((1.0 - perc_dr) * (1.0 - unpierceable_dr))
        damage_multiplier = 1.0 - effective_dr
        final_damage = math.ceil(_drop_float_error(final_damage * damage_multiplier))
        if strike.strike_type is StrikeType.POTENT:
            final_damage = math.trunc(
                _drop_float_error(final_damage * strike.potent_mult)
            )

        flat_dr = 0
        for effect in target_state.effects_on_strike:
            if effect.type == EffectType.FLAT_DR_STRIKE and self._strike_matches(
                strike,
                "target",
                effect.params,
                striker_special_ready=striker_special_ready,
                target_special_ready=target_special_ready,
                striker_special_triggers=striker_special_triggers,
                target_special_triggers=target_special_triggers,
                striker_special_used=striker_special_used,
                target_special_used=target_special_used,
            ):
                flat_dr += self._resolve_formula(
                    effect.params, target_state, striker_state
                )

        final_damage = max(0, final_damage - flat_dr)

        dmg_floor = None
        for effect in target_state.effects_on_strike:
            if effect.type == EffectType.DR_FLOOR and self._strike_matches(
                strike,
                "target",
                effect.params,
                striker_special_ready=striker_special_ready,
                target_special_ready=target_special_ready,
                striker_special_triggers=striker_special_triggers,
                target_special_triggers=target_special_triggers,
                striker_special_used=striker_special_used,
                target_special_used=target_special_used,
            ):
                floor = self._resolve_formula(
                    effect.params, target_state, striker_state
                )
                dmg_floor = floor if dmg_floor is None else min(dmg_floor, floor)

        if dmg_floor is not None and final_damage > dmg_floor:
            final_damage = dmg_floor

        lethal = final_damage >= target_state.current_hp
        if (
            lethal
            and target_state.current_hp > 1
            and self._miracle_survives(strike, target_miracle_triggers)
        ):
            final_damage = target_state.current_hp - 1  # survive at exactly 1 HP

        # Only the foe's first strike of the combat can be reflected. Reflex
        # sources stack; Briar applies only its highest percent.
        if strike.strike_type is StrikeType.FIRST and not strike.brave_second_hit:
            mitigated_amount = pre_mitigation_damage - final_damage
            briar_pct = 0
            for effect in target_state.effects_on_strike:
                if effect.type is EffectType.REFLEX:
                    target_state.reflect_bucket += mitigated_amount
                elif effect.type is EffectType.BRIAR:
                    pct = self._resolve_formula(
                        effect.params, target_state, striker_state
                    )
                    briar_pct = max(briar_pct, pct)
            if briar_pct:
                target_state.reflect_bucket += math.floor(
                    pre_mitigation_damage * briar_pct / 100
                )
        target_state.current_hp -= final_damage

        hit_heal = 0
        for effect in striker_state.effects_on_strike:
            if effect.type == EffectType.HEAL_STRIKE and self._strike_matches(
                strike,
                "striker",
                effect.params,
                striker_special_ready=striker_special_ready,
                target_special_ready=target_special_ready,
                striker_special_triggers=striker_special_triggers,
                target_special_triggers=target_special_triggers,
                striker_special_used=striker_special_used,
                target_special_used=target_special_used,
            ):
                hit_heal += self._resolve_formula(
                    effect.params, striker_state, target_state
                )
        self._apply_healing(strike.striker, hit_heal, phase="in_combat")

        if striker_special_triggers:
            striker_state.special_use_count += 1
            striker_state.current_cooldown = striker_state.unit.max_cooldown
        else:
            striker_breath = any(
                e.type == EffectType.OFF_BREATH for e in striker_state.effects_on_strike
            )
            striker_guard = any(
                e.type == EffectType.DEF_GUARD for e in striker_state.effects_on_strike
            )
            striker_breath_neut = any(
                e.type == EffectType.BREATH_NEUT
                for e in striker_state.effects_on_strike
            )
            striker_guard_neut = any(
                e.type == EffectType.GUARD_NEUT for e in striker_state.effects_on_strike
            )

            striker_charge = (
                1
                + int(striker_breath and not striker_breath_neut)
                - int(striker_guard and not striker_guard_neut)
            )
            striker_state.current_cooldown = max(
                0, striker_state.current_cooldown - striker_charge
            )

        if target_special_triggers:
            target_state.special_use_count += 1
            target_state.current_cooldown = target_state.unit.max_cooldown
        if target_state.special_use_count == initial_use_count:
            target_breath = any(
                e.type == EffectType.DEF_BREATH for e in target_state.effects_on_strike
            )
            target_guard = any(
                e.type == EffectType.OFF_GUARD for e in target_state.effects_on_strike
            )
            target_breath_neut = any(
                e.type == EffectType.BREATH_NEUT for e in target_state.effects_on_strike
            )
            target_guard_neut = any(
                e.type == EffectType.GUARD_NEUT for e in target_state.effects_on_strike
            )

            target_charge = (
                1
                + int(target_breath and not target_breath_neut)
                - int(target_guard and not target_guard_neut)
            )
            target_state.current_cooldown = max(
                0, target_state.current_cooldown - target_charge
            )

    def _apply_healing(self, role: UnitRole, amount: int, phase: str = "in_combat"):
        """Applies healing, with respect to the Deep Wounds effect.

        phase: "pre_combat" | "in_combat" | "post_combat"

        How it works:
        - Deep Wounds blocks ALL healing (all phases).
        - Neutralize Deep Wounds turns it off entirely.
        - Reduce Deep Wounds applies to pre_combat and in_combat by default;
            post_combat is still fully blocked UNLESS a post-combat-relief
            reduce effect is present (rn only L!Fae, but im adding this for a
            "just in case".
        - Reduce rounds the surviving heal UP (ceil).
        """
        if amount <= 0:
            return

        unit_state = self.combatant_states[role]
        foe_role: UnitRole = "defender" if role == "attacker" else "attacker"
        foe_state = self.combatant_states[foe_role]

        if phase == "post_combat":
            effects = unit_state.effects_after_combat
            dw_type = EffectType.DEEP_WOUNDS_POST_CBT
            neut_type = EffectType.NEUT_DEEP_WOUNDS_POST_CBT
            reduce_type = EffectType.REDUCE_DEEP_WOUNDS_POST_CBT
        else:
            effects = unit_state.effects_on_strike
            dw_type = EffectType.DEEP_WOUNDS_IN_CBT
            neut_type = EffectType.NEUT_DEEP_WOUNDS_IN_CBT
            reduce_type = EffectType.REDUCE_DEEP_WOUNDS_IN_CBT

        if any(e.type == dw_type for e in effects):
            if not any(e.type == neut_type for e in effects):
                survive = 1.0
                found = False
                for e in effects:
                    if e.type != reduce_type:
                        continue
                    owner, opponent = _owner_and_opponent(e, unit_state, foe_state)
                    pct = self._resolve_formula(e.params, owner, opponent)
                    survive *= (100 - pct) / 100
                    found = True
                if not found:
                    return
                amount = math.ceil(amount * survive)

        if amount <= 0:
            return
        new_hp = unit_state.current_hp + amount
        unit_state.current_hp = min(unit_state.unit.max_hp, new_hp)

    def _get_wta_percent(
        self, striker_state: CombatantState, target_state: CombatantState
    ) -> int:
        """Share of the striker's Atk the weapon triangle adds, as a signed percent.

        Base advantage is ±20%. Triangle Adept (on either combatant) amplifies
        an EXISTING advantage to a larger value (default ±40%). Cancel Affinity
        on either side neutralizes the Triangle Adept amplification, reverting
        to the base ±20%.

        A whole percent and not a multiplier: that share of Atk is truncated
        before it is added, which one multiplication does not reproduce, and
        1.4 has no exact float.
        """
        advantage = self._check_color_advantage(striker_state, target_state)
        if advantage == 0:
            return 0

        percent = 20

        ta_effects = [
            e
            for e in striker_state.effects_on_strike + target_state.effects_on_strike
            if e.type == EffectType.TRIANGLE_ADEPT
        ]
        cancel_affinity = any(
            e.type == EffectType.CANCEL_AFFINITY
            for e in striker_state.effects_on_strike + target_state.effects_on_strike
        )

        if ta_effects and not cancel_affinity:
            percent = max(
                self._resolve_formula(e.params, striker_state, target_state)
                if e.params
                else 40
                for e in ta_effects
            )

        return percent * advantage

    def _check_color_advantage(
        self, striker_state: CombatantState, target_state: CombatantState
    ) -> int:
        """Returns 1 (advantage), -1 (disadvantage), or 0 (neutral) based on the color triangle.

        TODO: Raven-Tome-style "treat Colorless as the weapon's color" effects
        have no EffectType yet — once added, check for them here before the
        plain color comparison.
        """
        striker_color = striker_state.unit.color
        target_color = target_state.unit.color

        for own, other, sign in (
            (striker_state, target_color, 1),
            (target_state, striker_color, -1),
        ):
            if other is Color.COLORLESS and any(
                e.type is EffectType.COLORLESS_ADVANTAGE for e in own.effects_on_strike
            ):
                return sign

        match striker_color:
            case Color.RED:
                return (
                    1
                    if target_color == Color.GREEN
                    else (-1 if target_color == Color.BLUE else 0)
                )
            case Color.GREEN:
                return (
                    1
                    if target_color == Color.BLUE
                    else (-1 if target_color == Color.RED else 0)
                )
            case Color.BLUE:
                return (
                    1
                    if target_color == Color.RED
                    else (-1 if target_color == Color.GREEN else 0)
                )
            case _:
                return 0

    @staticmethod
    def _attacker_matches(role: StrikeRole, effect: Effect) -> bool:
        """PULSE_STRIKE / SCOWL_STRIKE can name whose attack they wait for:
        "before unit's first attack" is attacker "unit", "before foe's first
        attack" is "foe", both read from the unit holding the effect. Without
        it, either side's matching strike counts."""
        attacker = effect.params.get("attacker")
        if attacker is None:
            return True
        return (attacker == "unit") == (role == "striker")

    @staticmethod
    def _matches_unit_types(params: dict, unit: Unit) -> bool:
        """No lists means every unit. A weapon entry may name a colour too
        ("COLORLESS BOW")."""
        moves = params.get("movement_types", [])
        weapons = params.get("weapon_types", [])
        if not moves and not weapons:
            return True
        return (
            unit.movement_type.name in moves
            or unit.weapon_type.name in weapons
            or f"{unit.color.name} {unit.weapon_type.name}" in weapons
        )

    def _effective_against(self, effect: Effect, target_state: CombatantState) -> bool:
        """True if an EFFECTIVE effect hits this target and none of the target's
        NEUT_EFFECTIVE effects shield the type that makes it vulnerable."""
        unit = target_state.unit
        if not self._matches_unit_types(effect.params, unit):
            return False
        neuts = [
            e.params
            for e in target_state.effects_on_strike
            if e.type is EffectType.NEUT_EFFECTIVE
        ]
        if any(not p.get("movement_types") and not p.get("weapon_types") for p in neuts):
            return False
        moves = effect.params.get("movement_types", [])
        weapons = effect.params.get("weapon_types", [])
        if not moves and not weapons:
            return not neuts
        by_move = unit.movement_type.name in moves and not any(
            unit.movement_type.name in p.get("movement_types", []) for p in neuts
        )
        by_weapon = self._matches_unit_types({"weapon_types": weapons}, unit) if weapons else False
        by_weapon = by_weapon and not any(
            unit.weapon_type.name in p.get("weapon_types", []) for p in neuts
        )
        return by_move or by_weapon

    def _staff_full_damage(self, striker_state) -> bool:
        """True if a Wrathful-type effect makes this staff deal full (non-halved)
        damage. Checks for a STAFF_FULL_DAMAGE effect in the striker's on-strike
        list. Returns False by default, so staves halve damage unless a Wrathful
        effect is present."""
        return any(
            e.type == EffectType.STAFF_FULL_DAMAGE
            for e in striker_state.effects_on_strike
        )

    def _miracle_survives(self, strike, target_miracle_triggers) -> bool:
        """True if a Miracle lets the target survive this lethal hit at 1 HP.

        Distinguished by the MIRACLE effect's params:
          - Special miracle: special == True (requires the target's Special
            charged/ready) and cannot be neutralized.
          - Skill miracle: otherwise. Once per combat (target_state.miracle_used),
            and neutralized by MIRACLE_NEUT (Fatal Smoke) on the attacker.

        Spends every one that can trigger on this hit, both kinds at once if both
        can: the Special's cooldown, miracle_used for a skill miracle. One that
        can't is left for a later hit.
        """
        striker_state = self.combatant_states[strike.striker]
        target_state = self.combatant_states[strike.target]
        miracle_neut = any(
            e.type == EffectType.MIRACLE_NEUT for e in striker_state.effects_on_strike
        )
        miracles = [
            e for e in target_state.effects_on_strike if e.type == EffectType.MIRACLE
        ]
        special_triggers = target_miracle_triggers and any(
            e.params.get("special", False) for e in miracles
        )
        skill_triggers = (
            not target_state.miracle_used
            and not miracle_neut
            and any(not e.params.get("special", False) for e in miracles)
        )
        if special_triggers:
            target_state.special_use_count += 1
            target_state.current_cooldown = target_state.unit.max_cooldown
        if skill_triggers:
            target_state.miracle_used = True
        return special_triggers or skill_triggers

    # ── After combat ─────────────────────────────────────────────────────────────

    def _resolve_after_combat(self):
        """Processes effects_after_combat: post-combat healing, damage and
        Great Talent.

        A unit at 0 HP or below is dead and gets nothing after combat; its HP is
        left as is, so overkill stays negative. The effects its side put on the
        survivor (applied_by "foe" / "enemy") don't fire either, whatever their
        type, unless flagged even_if_user_defeated ("if unit attacked" effects
        such as Pain or Essence Drain), while the survivor's own still do.
        DAMAGE_POST_CBT hits the unit holding it and floors at 1 HP.
        """
        for role, foe_role in (("attacker", "defender"), ("defender", "attacker")):
            state = self.combatant_states[role]
            foe_state = self.combatant_states[foe_role]
            if state.current_hp <= 0:
                continue
            effects = self._live_after_combat_effects(state, foe_state)

            heal = sum(
                self._resolve_formula(e.params, state, foe_state)
                for e in effects
                if e.type == EffectType.HEAL_POST_CBT
            )
            self._apply_healing(role, heal, phase="post_combat")

            dmg = sum(
                self._resolve_formula(e.params, state, foe_state)
                for e in effects
                if e.type == EffectType.DAMAGE_POST_CBT
            )
            if dmg > 0:
                state.current_hp = max(1, state.current_hp - dmg)

            for e in effects:
                if e.type == EffectType.GRANT_GREAT_TALENT_POST_CBT:
                    self._grant_great_talent(state, e.params)

    def _live_after_combat_effects(
        self, state: CombatantState, foe_state: CombatantState
    ) -> list[Effect]:
        """The unit's effects_after_combat, minus those a dead foe's side put on
        it that aren't flagged even_if_user_defeated."""
        if foe_state.current_hp > 0:
            return state.effects_after_combat
        return [
            e
            for e in state.effects_after_combat
            if e.applied_by not in ("foe", "enemy")
            or e.params.get("even_if_user_defeated", False)
        ]

    # ── Utils ──────────────────────────────────────────────────────────────────

    def _resolve_formula(
        self, params: dict, unit_state: CombatantState, foe_state: CombatantState
    ) -> int:
        """Resolves a {formula, multiplier, flat, min, max} param block into a number.

        flat may itself be a param block, resolved the same way and added on, so
        one value can sum two formulas (40% of max HP + burn_taken).
        """
        formula = params.get("formula", "")
        multiplier = params.get("multiplier", 0)
        flat = params.get("flat", 0)
        if isinstance(flat, dict):
            flat = self._resolve_formula(flat, unit_state, foe_state)
        min_val = params.get("min", 0)
        max_val = params.get("max", -1)
        variable = 0.0

        if formula:
            cs = unit_state.combat_stats
            match formula:
                case "bonus_count":
                    variable = unit_state.bonus_count
                case "all_bonus_penalty_both":  # mainly for empathy
                    variable = (
                        unit_state.bonus_count
                        + unit_state.penalty_count
                        + foe_state.bonus_count
                        + foe_state.penalty_count
                    )
                case "spaces_moved":
                    variable = unit_state.spaces_moved
                case "sum_visible_buffs":
                    buffs = unit_state.visible_buffs_eff or unit_state.visible_buffs
                    variable = sum(getattr(buffs, s) for s in COMBAT_STATS)
                case "sum_foe_visible_debuffs":
                    debuffs = foe_state.visible_debuffs_eff or foe_state.visible_debuffs
                    variable = sum(getattr(debuffs, s) for s in COMBAT_STATS)
                case "unit_max_hp":
                    variable = unit_state.unit.max_hp
                case "burn_taken":
                    variable = unit_state.burn_taken
                case "phantom_spd_diff":
                    # Distinct from the follow-up/Potent spd_diff locals in
                    # _determine_strike_sequence and _evaluate_potent_spd_check —
                    # this one is phantom-inclusive by name and by design.
                    variable = max(
                        0,
                        unit_state.cbt_stat_with_phantom("spd")
                        - foe_state.cbt_stat_with_phantom("spd"),
                    )
                case "foe_penalty_count":
                    variable = foe_state.penalty_count
                case "unit_cbt_atk":
                    variable = cs.atk if cs else unit_state.visible_stats.atk
                case "unit_cbt_spd":
                    variable = cs.spd if cs else unit_state.visible_stats.spd
                case "unit_cbt_def":
                    variable = cs.defense if cs else unit_state.visible_stats.defense
                case "unit_cbt_res":
                    variable = cs.res if cs else unit_state.visible_stats.res
                case "max_cooldown":
                    variable = unit_state.unit.max_cooldown
                case "num_bonus_and_penalties_on_unit":
                    variable = unit_state.bonus_count + unit_state.penalty_count
                case "foe_bonus_count":
                    variable = foe_state.bonus_count
                case "unit_penalty_count":
                    variable = unit_state.penalty_count
                case "foe_cbt_atk" | "foe_cbt_spd" | "foe_cbt_def" | "foe_cbt_res":
                    stat = formula.removeprefix("foe_cbt_").replace("def", "defense")
                    variable = getattr(foe_state.combat_stats or foe_state.visible_stats, stat)
                case (
                    "unit_visible_atk" | "unit_visible_spd" | "unit_visible_def" | "unit_visible_res"
                    | "foe_visible_atk" | "foe_visible_spd" | "foe_visible_def" | "foe_visible_res"
                ):
                    # "at start of combat": the stat screen, before combat boosts.
                    side, _, stat = formula.split("_")
                    state = unit_state if side == "unit" else foe_state
                    variable = getattr(state.visible_stats, stat.replace("def", "defense"))
                case "initiator_spaces_moved":
                    # "whoever initiated combat"; the defender never moves.
                    variable = max(unit_state.spaces_moved, foe_state.spaces_moved)
                case "cd_start_of_cbt":
                    variable = unit_state.cd_start_of_cbt
                case "hp_lost_in_cbt":
                    variable = max(0, unit_state.hp_start_of_cbt - unit_state.current_hp)
                case "foe_strike_count":
                    variable = foe_state.strike_count
                case "unit_strike_count":
                    variable = unit_state.strike_count
                case "allies_with_status":
                    variable = unit_state.unit.allies_with_status.get(params["status"], 0)
                case "highest_bonus_total":
                    buffs = unit_state.visible_buffs_eff or unit_state.visible_buffs
                    own = sum(getattr(buffs, s) for s in params.get("stats", COMBAT_STATS))
                    variable = max(own, unit_state.unit.highest_ally_bonus_total)
                case "foe_highest_penalty_total":
                    debuffs = foe_state.visible_debuffs_eff or foe_state.visible_debuffs
                    own = sum(getattr(debuffs, s) for s in COMBAT_STATS)
                    variable = max(own, foe_state.unit.highest_ally_penalty_total)
                case "foe_visible_buff" | "foe_fringe_buff":
                    # One stat at a time: "current bonus on each of foe's stats".
                    buffs = foe_state.visible_buffs_eff or foe_state.visible_buffs
                    variable = getattr(buffs, params["stat"])
                    if formula == "foe_fringe_buff" and foe_state.unit.allies_within_2_spaces > 0:
                        variable = max(
                            variable,
                            getattr(foe_state.unit.ally_bonuses_within_2_spaces, params["stat"]),
                        )
                case "foe_visible_debuff" | "unit_visible_debuff":
                    state = foe_state if formula.startswith("foe") else unit_state
                    debuffs = state.visible_debuffs_eff or state.visible_debuffs
                    variable = getattr(debuffs, params["stat"])
                case "foe_great_talent":
                    variable = getattr(foe_state.great_talent_total, params["stat"])
                case "unit_great_talent":
                    variable = getattr(unit_state.great_talent_total, params["stat"])
                case "visible_stat_lead":
                    # "difference between Def stats before combat", 0 if behind.
                    variable = max(
                        0,
                        getattr(unit_state.visible_stats, params["stat"])
                        - getattr(foe_state.visible_stats, params["stat"]),
                    )
                case (
                    "allies_within_1_space"
                    | "allies_within_2_spaces"
                    | "allies_within_3_spaces"
                    | "allies_within_3_rows_cols"
                ):
                    variable = getattr(unit_state.unit, formula)
                case (
                    "foe_allies_within_1_space"
                    | "foe_allies_within_2_spaces"
                    | "foe_allies_within_3_spaces"
                    | "foe_allies_within_3_rows_cols"
                ):
                    variable = getattr(foe_state.unit, formula.removeprefix("foe_"))
                case "greater_of" | "lesser_of" | "sum_of" | "product_of":
                    combine = {
                        "greater_of": max,
                        "lesser_of": min,
                        "sum_of": sum,
                        "product_of": math.prod,
                    }[formula]
                    variable = combine(
                        self._resolve_formula(block, unit_state, foe_state)
                        for block in params["of"]
                    )
                    multiplier = params.get("multiplier", 1)
                case _:
                    raise ValueError(f"Unknown formula '{formula}' in _resolve_formula")

        value = math.floor(_drop_float_error(variable * multiplier)) + flat
        if min_val >= 0:
            value = max(value, min_val)
        if max_val >= 0:
            value = min(value, max_val)
        return value

    def _strike_matches(
        self,
        strike: Strike,
        role: StrikeRole,
        params: dict,
        *,
        striker_special_ready: bool = False,
        target_special_ready: bool = False,
        striker_special_triggers: bool = False,
        target_special_triggers: bool = False,
        striker_special_used: bool = False,
        target_special_used: bool = False,
    ) -> bool:
        """Checks whether `params['strike']` applies to the current strike.
        `role` tells which side of this strike owns the effect, so the
        "unit_*"/"foe_*" cases can be read from that owner's point of view.
        The four flags are absolute: `_ready` means the Special could trigger,
        `_triggers` means it actually does on this strike.
        """
        raw = params.get("strike", StrikeMatch.EVERY_STRIKE)
        try:
            strike_match = StrikeMatch(raw)
        except ValueError:
            raise ValueError(f"Unknown strike value {raw!r} in _strike_matches") from None

        is_first = strike.strike_type is StrikeType.FIRST
        is_follow_up = strike.strike_type is StrikeType.FOLLOW_UP
        unit_triggers = striker_special_triggers if role == "striker" else target_special_triggers
        foe_triggers = target_special_triggers if role == "striker" else striker_special_triggers
        unit_ready = striker_special_ready if role == "striker" else target_special_ready
        foe_ready = target_special_ready if role == "striker" else striker_special_ready

        unit_used = striker_special_used if role == "striker" else target_special_used
        foe_used = target_special_used if role == "striker" else striker_special_used

        match strike_match:
            case StrikeMatch.EVERY_STRIKE:
                return True
            case StrikeMatch.FIRST_STRIKE:
                return is_first and not strike.brave_second_hit
            case StrikeMatch.FIRST_ATTACK:
                return is_first
            case StrikeMatch.FIRST_ATTACK_BRAVE:
                return is_first and strike.brave_second_hit
            case StrikeMatch.FIRST_FOLLOW_UP:
                return is_follow_up and not strike.brave_second_hit
            case StrikeMatch.FOLLOW_UP:
                return is_follow_up
            case StrikeMatch.FOLLOW_UP_BRAVE:
                return is_follow_up and strike.brave_second_hit
            case StrikeMatch.BOTH_FIRST_STRIKES:
                return not strike.brave_second_hit
            case StrikeMatch.BOTH_SECOND_STRIKES:
                return strike.brave_second_hit
            case StrikeMatch.CONSECUTIVE:
                return strike.consecutive
            case StrikeMatch.UNIT_SPECIAL_TRIGGERS:
                return unit_triggers
            case StrikeMatch.FOE_SPECIAL_TRIGGERS:
                return foe_triggers
            case StrikeMatch.UNIT_SPECIAL_READY:
                return unit_ready
            case StrikeMatch.FOE_SPECIAL_READY:
                return foe_ready
            case StrikeMatch.ANY_SPECIAL_READY:
                return striker_special_ready or target_special_ready
            case StrikeMatch.ANY_SPECIAL_READY_OR_TRIGGERED:
                return (
                    striker_special_ready
                    or target_special_ready
                    or striker_special_used
                    or target_special_used
                )
            case StrikeMatch.UNIT_SPECIAL_READY_OR_TRIGGERED:
                return unit_ready or unit_used
            case StrikeMatch.FOE_SPECIAL_READY_OR_TRIGGERED:
                return foe_ready or foe_used
            case _:
                raise ValueError(f"{strike_match!r} has no rule in _strike_matches")
