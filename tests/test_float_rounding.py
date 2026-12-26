"""
Percentages are exact: a result that is a whole number stays that number.

A float product can land just beside it (90 * 0.7 is 62.99999999999999, and
10 * (1 - 0.7) is 3.0000000000000004), and rounding then moves it by one.

Setup: sword infantry, 200 HP, 20 Def and Res, equal Spd, so the attacker hits
once for Atk - 20.
"""

import math

import pytest

from backend.build import Skill, StatBlock, Status
from backend.combatcalculator import CombatEngine, _drop_float_error
from backend.constants import SpecialType
from conftest import dealt_to_defender, order_unit


def status(effect, params):
    return Status(name=effect, type="bonus", effects=[
        {"effect": effect, "target": "self", "params": params, "conditions": []},
    ])


def damage_taken(attacker, *defender_statuses):
    defender = order_unit("D")
    defender.active_statuses.extend(defender_statuses)
    return dealt_to_defender(CombatEngine(attacker, defender).simulate())


@pytest.mark.parametrize("percents, hit, taken", [
    ([70], 10, 3),
    ([70], 20, 6),
    ([40, 50], 10, 3),
    ([40, 50], 20, 6),
])
def test_percent_reduction_leaves_a_whole_number_alone(percents, hit, taken):
    """30% of 10 is exactly 3. 40% then 50% also leave 30%."""
    reductions = [
        status("PERC_DR_STRIKE", {"flat": p, "strike": "every_strike", "piercable": True})
        for p in percents
    ]
    assert damage_taken(order_unit("A", atk=20 + hit), *reductions) == taken


def test_percent_reduction_still_rounds_a_real_fraction_up():
    """30% of 11 is 3.3, so 4."""
    reduction = status("PERC_DR_STRIKE", {"flat": 70, "strike": "every_strike", "piercable": True})
    assert damage_taken(order_unit("A", atk=31), reduction) == 4


def test_area_of_effect_reduction_leaves_a_whole_number_alone():
    """The area-of-effect Special deals 10, cut by 70% to 3. The hit then adds 10."""
    attacker = order_unit("A", atk=30)
    attacker.special = Skill(
        name="AoE", slot="special", might=0, slaying=0, cooldown=1,
        visible_stats=StatBlock(), allowed_movement_types=[], allowed_weapon_types=[],
        special_type=SpecialType.AOE,
        effects=[{"effect": "TRIGGER_AOE", "target": "self", "params": {"coefficient": 1}, "conditions": []}],
    )
    attacker.max_cooldown = attacker.pre_charge = 1

    assert damage_taken(attacker, status("PERC_DR_AOE", {"flat": 70})) == 3 + 10


@pytest.mark.parametrize("atk, seventy_percent", [(90, 63), (91, 63), (80, 56)])
def test_formula_multiplier_leaves_a_whole_number_alone(atk, seventy_percent):
    """"Damage +70% of unit's Atk": 70% of 90 is exactly 63, of 91 is 63.7."""
    attacker = order_unit("A", atk=atk)
    attacker.active_statuses.append(status("FLAT_DAMAGE_STRIKE", {
        "formula": "unit_cbt_atk", "multiplier": 0.7, "strike": "every_strike",
    }))
    assert damage_taken(attacker) == atk - 20 + seventy_percent


@pytest.mark.parametrize("percent", range(5, 101, 5))
def test_every_whole_result_survives_the_product(percent):
    """All the 5% steps skills use (Potent's included) on every hit up to 200."""
    for damage in range(201):
        product = _drop_float_error(damage * (percent / 100))
        assert math.floor(product) == damage * percent // 100
        assert math.ceil(product) == -(-damage * percent // 100)
