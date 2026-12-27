"""
HP conditions read during combat, on the two skills that need them: Flare ("if
unit's HP >= 70% when Special triggers") and Everliving Domain ("if unit's HP >=
75% and foe would reduce unit's HP to 0"). Expected numbers are worked by hand.
"""

import pytest

from backend.build import Skill, StatBlock, Unit
from backend.combatcalculator import CombatEngine
from backend.constants import Color, MovementType, SpecialType, WeaponType


def unit(name, weapon_type=WeaponType.TOME, **stats):
    base = dict(hp=100, atk=40, spd=20, defense=20, res=20)
    base.update(stats)
    return Unit(
        name=name, movement_type=MovementType.INFANTRY, weapon_type=weapon_type,
        color=Color.RED, **base,
    )


def skill(effects, slot="c", **overrides):
    fields = dict(
        name="Test", slot=slot, might=0, slaying=0, cooldown=0, visible_stats=StatBlock(),
        effects=effects, allowed_movement_types=[], allowed_weapon_types=[],
    )
    fields.update(overrides)
    return Skill(**fields)


def hp(kind, threshold, target="self"):
    return {"type": kind, "params": {"threshold": threshold, "target": target}}


def on_strike(effect, condition, target="self", **params):
    return {"effect": effect, "target": target, "params": params, "conditions": [condition]}


def flare():
    """Against 20 Res: 60% of it is 12, 40% is 8."""
    above, below = hp("cbt_hp_above_pct", 70), hp("cbt_hp_below_pct", 70)
    trigger = {"strike": "unit_special_triggers"}
    return skill(
        [
            on_strike("FLAT_DAMAGE_STRIKE", above, flat=12, **trigger),
            on_strike("FLAT_DAMAGE_STRIKE", below, flat=8, **trigger),
            on_strike("HEAL_STRIKE", below, formula="unit_max_hp", multiplier=0.3, **trigger),
        ],
        slot="special", cooldown=3, special_type=SpecialType.OFF,
    )


def fight(attacker, defender):
    result = CombatEngine(attacker, defender).simulate()
    return result["attacker_final_hp"], result["defender_final_hp"]


@pytest.mark.parametrize(
    "foe_atk, expected",
    [
        # 40-20 = 20 per hit. The foe's 30 leaves 70/100: +12, no heal.
        (50, (70, 100 - 20 - 32)),
        # Its 31 leaves 69/100: +8, and 30 HP back. HP was 100% at start of combat.
        (51, (99, 100 - 20 - 28)),
    ],
)
def test_flare_reads_hp_when_the_special_triggers(foe_atk, expected):
    """Special at 2: the first hit and the foe's counter charge it, so it
    triggers on the follow-up."""
    attacker = unit("Flare", spd=30)
    attacker.special = flare()
    attacker.pre_charge = 1
    assert fight(attacker, unit("Foe", atk=foe_atk)) == expected


EVERLIVING = on_strike("MIRACLE", hp("cbt_hp_above_pct", 75))


def everliving(current_hp, foe_atk):
    """The holder is hit twice for foe_atk - 20 and never attacks for damage."""
    holder = unit("Ymir", atk=0)
    holder.c_slot = skill([EVERLIVING])
    holder.current_hp = current_hp
    return fight(unit("Foe", atk=foe_atk, spd=30), holder)[1]


def test_everliving_domain_survives_from_its_threshold():
    """75/100, hit for 75: down to 1, and the follow-up finishes it, the once
    per combat Miracle being spent and 1 HP being under 75%."""
    assert everliving(75, 95) <= 0


def test_everliving_domain_saves_a_unit_hit_once():
    holder = unit("Ymir", atk=0, hp=50)
    holder.c_slot = skill([EVERLIVING])
    assert fight(unit("Foe", atk=90), holder)[1] == 1


def test_everliving_domain_is_lost_to_the_first_hit():
    """100/100 at start of combat, 40 after a hit for 60: the second is lethal."""
    assert everliving(100, 80) == -20


def test_start_hp_does_not_move_during_combat():
    """The same Miracle on start_hp keeps holding after that first hit."""
    holder = unit("Ymir", atk=0)
    holder.c_slot = skill([on_strike("MIRACLE", hp("start_hp_above_pct", 75))])
    assert fight(unit("Foe", atk=80, spd=30), holder)[1] == 1


def test_everliving_domain_reaches_an_ally():
    ally = unit("Ymir")
    ally.c_slot = skill([on_strike("MIRACLE", hp("cbt_hp_above_pct", 75), target="ally")])
    holder = unit("Saved", atk=0, hp=50)
    holder.allies.append(ally)
    assert fight(unit("Foe", atk=90), holder)[1] == 1


@pytest.mark.parametrize("group, other", [("any_of", 101), ("all_of", 1)])
def test_nested_conditions_are_checked_again_at_each_strike(group, other):
    """+10 per hit while the foe is at 75% or more: 100 -> 70 with the bonus,
    then 70 -> 50 without it. The other condition never holds in the any_of and
    always does in the all_of."""
    attacker = unit("A", spd=30)
    nested = {group: [hp("cbt_hp_above_pct", 75, "foe"), hp("cbt_hp_above_pct", other, "foe")]}
    attacker.c_slot = skill([on_strike("FLAT_DAMAGE_STRIKE", nested, flat=10, strike="every_strike")])
    assert fight(attacker, unit("Foe", atk=0))[1] == 50


def test_an_effect_can_come_back_when_hp_rises():
    """At 60/100 the bonus is off for the first hit, which heals 30. At 90 the
    follow-up has it: 20, then 30."""
    attacker = unit("A", spd=30)
    attacker.current_hp = 60
    attacker.c_slot = skill([
        on_strike("FLAT_DAMAGE_STRIKE", hp("cbt_hp_above_pct", 70), flat=10, strike="every_strike"),
        {"effect": "HEAL_STRIKE", "target": "self", "params": {"flat": 30, "strike": "every_strike"}},
    ])
    assert fight(attacker, unit("Foe", atk=0)) == (100, 50)


@pytest.mark.parametrize("holder_hp, foe_hp", [(75, 100), (74, 80)])
def test_an_effect_put_on_the_foe_reads_its_owner_hp(holder_hp, foe_hp):
    """A "foe" effect sits in the foe's list, but "self" is still the unit
    holding the skill: here its own HP lets the foe take 20 less."""
    holder = unit("Holder")
    holder.current_hp = holder_hp
    holder.c_slot = skill([
        on_strike("FLAT_DR_STRIKE", hp("cbt_hp_above_pct", 75), target="foe", flat=20, strike="every_strike"),
    ])
    assert fight(holder, unit("Foe", atk=0))[1] == foe_hp


def test_deep_wounds_blocks_healing_before_the_first_strike():
    """Why Deep Wounds can't be gated on cbt_hp: it is read before any strike."""
    healed = unit("Healed", atk=0)
    healed.current_hp = 50
    healed.c_slot = skill([{"effect": "BURN_HEAL", "target": "self", "params": {"flat": 30}}])
    assert fight(healed, unit("Foe", atk=0))[0] == 80
    foe = unit("Foe", atk=0)
    foe.c_slot = skill([{"effect": "DEEP_WOUNDS_IN_CBT", "target": "foe"}])
    assert fight(healed, foe)[0] == 50
