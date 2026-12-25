"""
What a few Book X skills do for the unit holding them. Every expected number was
worked out by hand from the skill text. Units have 40 Atk and 30 in the rest;
a tome foe can't counter the sword unit.
"""

import pytest

from backend.build import Skill, StatBlock, Unit
from backend.combatcalculator import CombatEngine
from backend.constants import Color, MovementType, SpecialType, WeaponType
from backend.jsonbootupstuff import SKILL_DATABASE

BONUSES = StatBlock(atk=6, defense=6)


def make(name, weapon_type=WeaponType.SWORD, **stats):
    base = dict(hp=300, atk=40, spd=30, defense=30, res=30)
    base.update(stats)
    return Unit(name=name, movement_type=MovementType.INFANTRY, weapon_type=weapon_type,
                color=Color.GREEN, **base)


def skill(effects=(), slot="passive_b", **overrides):
    fields = dict(
        name="Test", slot=slot, might=0, slaying=0, cooldown=0, visible_stats=StatBlock(),
        effects=list(effects), allowed_movement_types=[], allowed_weapon_types=[],
    )
    fields.update(overrides)
    return Skill(**fields)


def fight(attacker, defender):
    engine = CombatEngine(attacker, defender)
    result = engine.simulate()
    return engine, 300 - result["attacker_final_hp"], 300 - result["defender_final_hp"]


@pytest.mark.parametrize("each, ally_total, charge", [
    (9, 0, 3),    # +9 to all four stats is 36, / 12
    (6, 0, 2),    # 24
    (5, 0, 1),    # 20, rounded down
    (2, 0, 0),    # 8
    (0, 36, 3),   # an ally has the highest total
])
def test_mighty_growl_charges_1_per_12_bonuses(each, ally_total, charge):
    """Cooldown 5, and its two attacks charge it twice."""
    unit = make("Unit")
    unit.special = SKILL_DATABASE["Mighty Growl"]
    unit.visible_buffs = StatBlock(atk=each, spd=each, defense=each, res=each)
    unit.highest_ally_bonus_total = ally_total
    engine, _, _ = fight(unit, make("Foe", WeaponType.TOME))
    assert engine.combatant_states["attacker"].current_cooldown == 5 - 2 - charge


@pytest.mark.parametrize("name, slot, hit", [
    # Atk 40+6, foe's Def 30+6-6-5 = 25: 21, and 20% of 30 Spd
    ("True Love", "b_slot", 27),
    # Atk 40+16+5+6 = 67 against 25: 42, +20
    ("Axe of Troubles (Refined)", "weapon", 62),
    # Atk 40+16+3 (grants)+3+10+6 = 78, Def 30+6-6-3 = 27: 51, +20
    ("Divine Sea Spear (Refined)", "weapon", 71),
])
def test_the_foes_bonuses_turn_against_it(name, slot, hit):
    """Atk/Def+6 on the foe is taken away and given to the unit. All hit twice."""
    unit, foe = make("Unit"), make("Foe", WeaponType.TOME)
    setattr(unit, slot, SKILL_DATABASE[name])
    foe.visible_buffs = BONUSES
    assert fight(unit, foe)[2] == 2 * hit


def test_lioness_blade_special_ignores_damage_reduction():
    """Atk 40+16+6+10 = 72 against 30: 42, +20 = 62. The foe halves the
    follow-up, but not the first hit, which triggers the Special."""
    unit, foe = make("Unit"), make("Foe", WeaponType.TOME)
    unit.weapon = SKILL_DATABASE["Lioness Blade (Refined)"]
    unit.special = skill(slot="special", cooldown=4, special_type=SpecialType.OFF)
    unit.pre_charge = unit.max_cooldown
    foe.b_slot = skill([{
        "effect": "PERC_DR_STRIKE", "target": "self", "conditions": [],
        "params": {"piercable": True, "flat": 50, "strike": "every_strike"},
    }])
    assert fight(unit, foe)[2] == 62 + 31


@pytest.mark.parametrize("res, x", [(30, 2), (29, 2), (31, 1)])
def test_candy_scythe_is_twice_as_strong_if_def_is_not_below_res(res, x):
    """Atk 40+16+10 = 66 against 30-5X, +25, three times with Potent. The foe's
    cooldown goes 3, 2 (hit), +X, then -3 for its attack and two more hits."""
    unit, foe = make("Unit"), make("Foe", res=res)
    unit.weapon = SKILL_DATABASE["Candy Scythe"]
    foe.special = skill(slot="special", cooldown=5, special_type=SpecialType.OFF)
    foe.pre_charge = 2
    engine, _, dealt = fight(unit, foe)
    assert dealt == 3 * (66 - (30 - 5 * x) + 25)
    assert engine.combatant_states["defender"].current_cooldown == 2 + x - 3


@pytest.mark.parametrize("own_def, foe_spd, hits", [
    # Def 40 against 25: X = 10 + 15 * 2 = 40, so it follows up while up to 35 slower
    (30, 80, 2), (30, 81, 1),
    # Def 10 against 25: X = 10, up to 5 slower
    (0, 50, 2), (0, 51, 1),
])
def test_bitter_winter_eases_the_units_follow_up(own_def, foe_spd, hits):
    """40 Spd against foe_spd - 5. Atk 40+14+10 = 64 against 25, +25. At X = 10
    Potent has the same reach, so it adds a third hit there."""
    unit, foe = make("Unit", WeaponType.TOME, defense=own_def), make("Foe", spd=foe_spd)
    unit.weapon = SKILL_DATABASE["Bitter Winter"]
    if own_def == 0 and hits == 2:
        hits = 3
    assert fight(unit, foe)[2] == hits * 64


@pytest.mark.parametrize("own_def, foe_spd, hits", [
    (30, 89, 1), (30, 90, 2),   # X = 40: needs 45 more Spd than 40
    (0, 59, 1), (0, 60, 2),     # X = 10: needs 15 more
])
def test_bitter_winter_hinders_the_foes_follow_up(own_def, foe_spd, hits):
    """The foe hits for 85 - 40 - 15."""
    unit = make("Unit", WeaponType.TOME, defense=own_def)
    unit.weapon = SKILL_DATABASE["Bitter Winter"]
    foe = make("Foe", WeaponType.TOME, atk=90, spd=foe_spd)
    assert fight(foe, unit)[2] == hits * 30
