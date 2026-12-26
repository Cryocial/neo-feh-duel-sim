"""
The skill Miracle: survive a lethal hit at 1 HP, once per combat. Specials with
a Miracle of their own are in test_special.py.

Setup: sword infantry, 40 Atk, 20 Def, equal Spd: every hit deals 20. The unit
with the Miracle defends at 10 max HP, so every hit is lethal.
"""

import pytest

from backend.build import Skill, StatBlock, Status
from backend.combatcalculator import CombatEngine
from backend.constants import SpecialType
from conftest import dealt_to_attacker, order_unit, seq_status


def effect(name, **params):
    return {"effect": name, "target": "self", "params": params, "conditions": []}


def defender(*effects, miracle_special_cooldown=None, charged=0):
    unit = order_unit("D", hp=10)
    unit.active_statuses.append(Status(name="Test", type="bonus", effects=list(effects)))
    if miracle_special_cooldown is not None:
        unit.special = Skill(
            name="Miracle Special", slot="special", might=0, slaying=0,
            cooldown=miracle_special_cooldown, visible_stats=StatBlock(),
            allowed_movement_types=[], allowed_weapon_types=[],
            special_type=SpecialType.MIRACLE, effects=[effect("MIRACLE", special=True)],
        )
        unit.max_cooldown, unit.pre_charge = miracle_special_cooldown, charged
    return unit


def doubling_attacker():
    unit = order_unit("A")
    unit.active_statuses.append(seq_status("GFU"))
    return unit


# The unit heals 7 on its counter, so it is above 1 HP again for the second hit.
MIRACLE_AND_HEAL = (effect("MIRACLE"), effect("HEAL_STRIKE", flat=7, strike="every_strike"))


def test_a_skill_miracle_works_once_per_combat():
    result = CombatEngine(doubling_attacker(), defender(*MIRACLE_AND_HEAL)).simulate()

    assert result["defender_final_hp"] == 1 + 7 - 20


def test_a_miracle_special_that_is_not_ready_gives_no_second_skill_miracle():
    """The Special never charges enough to trigger, so only the skill saves the
    unit, and only once."""
    unit = defender(*MIRACLE_AND_HEAL, miracle_special_cooldown=5)
    engine = CombatEngine(doubling_attacker(), unit)
    result = engine.simulate()

    assert result["defender_final_hp"] == 1 + 7 - 20
    assert engine.combatant_states["defender"].special_use_count == 0


def test_a_miracle_special_does_not_spend_the_skill_miracle():
    """The Special, ready from the start, is the unit's only Miracle here."""
    engine = CombatEngine(order_unit("A"), defender(miracle_special_cooldown=5, charged=5))
    result = engine.simulate()

    state = engine.combatant_states["defender"]
    assert result["defender_final_hp"] == 1
    assert (state.special_use_count, state.miracle_used) == (1, False)


@pytest.mark.parametrize("skill_comes_first", [True, False])
def test_both_miracles_are_used_when_both_can_trigger(skill_comes_first):
    """Whatever their order: the weapon is read before the Special, a status
    after. The unit is above 1 HP again for the second hit, and has nothing left
    to survive it."""
    if skill_comes_first:
        unit = defender(miracle_special_cooldown=5, charged=5)
        unit.weapon = Skill(
            name="Miracle weapon", slot="weapon", might=0, slaying=0, cooldown=0,
            visible_stats=StatBlock(), allowed_movement_types=[], allowed_weapon_types=[],
            effects=list(MIRACLE_AND_HEAL),
        )
    else:
        unit = defender(*MIRACLE_AND_HEAL, miracle_special_cooldown=5, charged=5)
    engine = CombatEngine(doubling_attacker(), unit)
    result = engine.simulate()

    state = engine.combatant_states["defender"]
    assert (state.special_use_count, state.miracle_used) == (1, True)
    assert result["defender_final_hp"] == 1 + 7 - 20


def test_the_special_still_works_after_the_skill_miracle_triggered_alone():
    """The Special has 2 counts left, so only the skill saves the unit from the
    first hit. That hit and the counter charge the Special for the second."""
    unit = defender(*MIRACLE_AND_HEAL, miracle_special_cooldown=5, charged=3)
    engine = CombatEngine(doubling_attacker(), unit)
    result = engine.simulate()

    state = engine.combatant_states["defender"]
    assert (state.special_use_count, state.miracle_used) == (1, True)
    assert result["defender_final_hp"] == 1


def test_a_neutralized_skill_miracle_is_not_used_up_by_the_special():
    """Fatal Smoke stops the skill, so the Special triggers alone."""
    attacker = order_unit("A")
    attacker.active_statuses.append(seq_status("MIRACLE_NEUT"))
    engine = CombatEngine(attacker, defender(effect("MIRACLE"), miracle_special_cooldown=5, charged=5))
    result = engine.simulate()

    state = engine.combatant_states["defender"]
    assert (state.special_use_count, state.miracle_used) == (1, False)
    assert result["defender_final_hp"] == 1


def test_reflex_does_not_return_the_damage_miracle_prevented():
    """Reflex returns what percent and flat reductions took off. There are none
    here, so the counter deals its usual 20."""
    result = CombatEngine(order_unit("A"), defender(effect("REFLEX"), effect("MIRACLE"))).simulate()

    assert result["defender_final_hp"] == 1
    assert dealt_to_attacker(result) == 20


def test_reflex_returns_the_reduction_on_a_hit_that_miracle_survives():
    """5 off the 20, and the 15 left is still lethal: the counter deals 20 + 5."""
    unit = defender(effect("REFLEX"), effect("MIRACLE"), effect("FLAT_DR_STRIKE", flat=5, strike="every_strike"))
    result = CombatEngine(order_unit("A"), unit).simulate()

    assert result["defender_final_hp"] == 1
    assert dealt_to_attacker(result) == 25
