"""
Conditions on an ally's skill. By default they check the unit being supported;
with `"unit": "giver"` they check the ally that has the skill.

    "inflicts Def-7 on foe if foe's Res < unit's Res"

where "unit" is the ally with the skill, not the one fighting.

Setup: the 40 Atk attacker deals 20 to a 20 Def foe, or 27 with Def-7.
"""

import pytest

from backend.build import Skill, StatBlock, Status, Unit
from backend.combatcalculator import CombatEngine
from backend.constants import Color, MovementType, WeaponType

RES_CHECK = {"type": "visible_stat_check", "params": {"stat": "res", "margin": 1}}


def make_unit(name, hp=100, atk=40, spd=10, res=20):
    return Unit(
        name=name, movement_type=MovementType.INFANTRY, weapon_type=WeaponType.SWORD,
        color=Color.COLORLESS, hp=hp, atk=atk, spd=spd, defense=20, res=res,
    )


def crux(*conditions):
    return Skill(
        name="Def Crux", slot="c", might=0, slaying=0, cooldown=0,
        visible_stats=StatBlock(), allowed_movement_types=[], allowed_weapon_types=[],
        effects=[{
            "effect": "STAT_DAUNT", "target": "enemy",
            "params": {"stats": ["defense"], "flat": 7}, "conditions": list(conditions),
        }],
    )


def of_giver(condition):
    return {**condition, "unit": "giver"}


def dealt(giver, attacker, foe_res=30):
    attacker.allies.append(giver)
    result = CombatEngine(attacker, make_unit("D", atk=0, res=foe_res)).simulate()
    return 100 - result["defender_final_hp"]


def giver_with(condition, **stats):
    unit = make_unit("Giver", **stats)
    unit.c_slot = crux(condition)
    return unit


def test_a_condition_checks_the_supported_unit_by_default():
    assert dealt(giver_with(RES_CHECK, res=20), make_unit("A", res=40)) == 27
    assert dealt(giver_with(RES_CHECK, res=40), make_unit("A", res=20)) == 20


def test_an_in_combat_spd_check_uses_the_supported_units_spd():
    """A Drive giving +5 damage "if unit's Spd > foe's Spd": the foe has 10."""
    def dealt_with(giver_spd, supported_spd):
        giver = make_unit("Giver", spd=giver_spd)
        giver.c_slot = crux({"type": "cbt_stat_check", "params": {"stat": "spd", "margin": 1}})
        giver.c_slot.effects[0].update(
            effect="FLAT_DAMAGE_STRIKE", target="ally",
            params={"flat": 5, "strike": "every_strike"},
        )
        return dealt(giver, make_unit("A", spd=supported_spd))

    assert dealt_with(giver_spd=5, supported_spd=14) == 25
    assert dealt_with(giver_spd=40, supported_spd=10) == 20


def test_a_giver_condition_checks_the_ally_with_the_skill():
    check = of_giver(RES_CHECK)

    assert dealt(giver_with(check, res=40), make_unit("A", res=20)) == 27
    assert dealt(giver_with(check, res=20), make_unit("A", res=40)) == 20


def test_a_giver_check_sees_the_givers_visible_buffs():
    giver = giver_with(of_giver(RES_CHECK), res=28)
    giver.visible_buffs = StatBlock(res=6)

    assert dealt(giver, make_unit("A")) == 27


def test_a_giver_hp_check_reads_the_givers_hp():
    check = of_giver({"type": "hp_above_pct", "params": {"threshold": 50}})
    healthy, hurt = giver_with(check), giver_with(check)
    hurt.current_hp = 10

    assert dealt(healthy, make_unit("A")) == 27
    assert dealt(hurt, make_unit("A")) == 20


def test_a_giver_check_counts_the_givers_statuses():
    check = of_giver({"type": "bonus_penalty_total", "params": {"min_count": 1}})
    giver = giver_with(check)
    giver.active_statuses.append(Status(name="Any", type="penalty", effects=[]))

    assert dealt(giver, make_unit("A")) == 27
    assert dealt(giver_with(check), make_unit("A")) == 20


def test_a_giver_check_works_inside_any_of():
    check = {"any_of": [of_giver(RES_CHECK), {"type": "foe_color", "params": {"colors": ["RED"]}}]}

    assert dealt(giver_with(check, res=40), make_unit("A", res=20)) == 27
    assert dealt(giver_with(check, res=20), make_unit("A", res=40)) == 20


def test_the_giver_has_no_combat_stats_to_check():
    check = of_giver({"type": "cbt_stat_check", "params": {"stat": "res"}})
    giver = giver_with({"type": "unit_initiates"})
    giver.c_slot = crux()
    giver.c_slot.effects[0].update(
        effect="DR_PIERCE", target="ally",
        params={"value": 50, "strike": "every_strike"}, conditions=[check],
    )

    with pytest.raises(ValueError, match="isn't in this combat"):
        dealt(giver, make_unit("A"))


def test_a_giver_check_on_a_units_own_skill_is_rejected():
    attacker = make_unit("A")
    attacker.c_slot = crux(of_giver(RES_CHECK))
    attacker.c_slot.effects[0]["target"] = "foe"

    with pytest.raises(ValueError, match="no ally gives this effect"):
        dealt(make_unit("Giver"), attacker)
