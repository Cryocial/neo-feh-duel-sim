"""
Book X skills, fought for real. Every expected number was worked out by hand
from the skill text, not read off the engine.
"""

import pytest

from backend.build import Skill, StatBlock, Unit
from backend.combatcalculator import CombatEngine
from backend.constants import Color, MovementType, SpecialType, WeaponType
from backend.jsonbootupstuff import SEAL_DATABASE, SKILL_DATABASE


def make(name, weapon_type=WeaponType.SWORD, color=Color.GREEN, move=MovementType.INFANTRY, **stats):
    base = dict(hp=300, atk=40, spd=30, defense=30, res=30)
    base.update(stats)
    return Unit(name=name, movement_type=move, weapon_type=weapon_type, color=color, **base)


def skill(effects, slot="passive_b", **overrides):
    fields = dict(
        name="Test", slot=slot, might=0, slaying=0, cooldown=0, visible_stats=StatBlock(),
        effects=effects, allowed_movement_types=[], allowed_weapon_types=[],
    )
    fields.update(overrides)
    return Skill(**fields)


def effect(kind, target="self", conditions=(), **params):
    return {"effect": kind, "target": target, "params": params, "conditions": list(conditions)}


def fight(attacker, defender):
    engine = CombatEngine(attacker, defender)
    result = engine.simulate()
    return engine, result["attacker_final_hp"], result["defender_final_hp"]


def edelgard():
    unit = make("Edelgard", WeaponType.AXE, move=MovementType.ARMOR, hp=47, atk=49, spd=30, defense=49, res=37)
    unit.weapon = SKILL_DATABASE["Black Eagle Axe"]
    return unit


def test_black_eagle_axe():
    """Atk 49+16+15 = 80. The foe carries Exposure, Frozen and Def Shackle: three
    penalties, so Def -(3+4) = 28. 80-28 = 52, +25, +10 Exposure = 87, twice.
    The foe's 60 Atk can't get past 49+15 Def."""
    _, own, foe = fight(edelgard(), make("Foe", atk=60, spd=35, defense=35))
    assert (own, foe) == (47, 300 - 2 * 87)


def test_united_storm_uses_the_greater_def():
    """Her Def is 64, the foe's 28: the Special adds 64 to the first hit."""
    unit = edelgard()
    unit.special = SKILL_DATABASE["United Storm"]
    assert unit.max_cooldown == 4  # 5, accelerated by the axe
    unit.pre_charge = 4
    _, _, foe = fight(unit, make("Foe", atk=60, spd=35, defense=35))
    assert foe == 300 - (87 + 64) - 87


def test_chosen_sword_attacks_twice_with_higher_def():
    """Atk 40+16+6 (granted)+16 = 78 against 30 Def is 48, +25 = 73, twice."""
    unit = make("Unit", defense=40)
    unit.weapon = SKILL_DATABASE["Chosen Sword"]
    _, _, foe = fight(unit, make("Foe"))
    assert foe == 300 - 2 * 73


def test_chosen_sword_second_way_in_is_two_allies():
    unit = make("Unit", defense=0)
    unit.weapon = SKILL_DATABASE["Chosen Sword"]
    assert fight(unit, make("Foe"))[2] == 300 - 73
    unit.allies_within_3_rows_cols = 2
    assert fight(unit, make("Foe"))[2] == 300 - 2 * 73


def test_all_for_one_scales_with_allies():
    """40% + 20% per ally of 50 Spd: 20 with none, 40 with two, capped at 50."""
    for allies, bonus in ((0, 20), (2, 40), (5, 50)):
        unit = make("Unit", spd=50)
        unit.special = SKILL_DATABASE["All for One"]
        unit.pre_charge = unit.max_cooldown
        unit.allies_within_3_rows_cols = allies
        assert fight(unit, make("Foe", spd=50))[2] == 300 - 10 - bonus


@pytest.mark.parametrize("weapon,neutralized", [
    (WeaponType.SWORD, True), (WeaponType.DRAGON, True), (WeaponType.BEAST, True),
    (WeaponType.TOME, False), (WeaponType.BOW, False),
])
def test_dull_close_reads_the_whole_weapon_list(weapon, neutralized):
    unit = make("Unit")
    unit.s_slot = SEAL_DATABASE["Dull Close 3"]
    foe = make("Foe", weapon)
    foe.visible_buffs = StatBlock(defense=6)
    assert fight(unit, foe)[2] == 300 - (10 if neutralized else 4)


def test_wyvern_flight_penalty_is_capped_and_needs_spd():
    """Half of a 40 Def lead is 20, capped at 7: Atk-Def goes from 10 to 17."""
    unit = make("Unit", defense=70)
    unit.s_slot = SEAL_DATABASE["Wyvern Flight 3"]
    assert fight(unit, make("Foe"))[2] == 300 - 17
    assert fight(unit, make("Foe", spd=41))[2] == 300 - 10


def test_effective_only_hits_the_named_types():
    """40 Atk becomes 60 against a flier, and stays 40 against infantry."""
    bow = skill([effect("EFFECTIVE", movement_types=["FLIER"], weapon_types=[], strike="every_strike")], "weapon")
    for move, damage in ((MovementType.FLIER, 60 - 30), (MovementType.INFANTRY, 10)):
        unit = make("Unit", WeaponType.BOW)
        unit.weapon = bow
        assert fight(unit, make("Foe", move=move))[2] == 300 - damage


def test_neut_effective_shields_only_its_own_type():
    unit = make("Unit")
    unit.weapon = skill([effect("EFFECTIVE", movement_types=["FLIER"], weapon_types=[], strike="every_strike")], "weapon")
    foe = make("Foe", move=MovementType.FLIER)
    foe.a_slot = skill([effect("NEUT_EFFECTIVE", movement_types=["ARMOR"], weapon_types=[])])
    assert fight(unit, foe)[2] == 300 - 30
    foe.a_slot = skill([effect("NEUT_EFFECTIVE", movement_types=["FLIER"], weapon_types=[])])
    assert fight(unit, foe)[2] == 300 - 10


OFF = dict(slot="special", special_type=SpecialType.OFF)


@pytest.mark.parametrize("attacker,left", [("unit", 2), ("foe", 2), (None, 1)])
def test_pulse_waits_for_the_named_attacker(attacker, left):
    """Cooldown 5, one charge per exchange of blows (2), one Pulse 1."""
    params = dict(flat=1, strike="first_strike")
    if attacker:
        params["attacker"] = attacker
    unit = make("Unit")
    unit.special = skill([], cooldown=5, **OFF)
    unit.b_slot = skill([effect("PULSE_STRIKE", **params)])
    engine, _, _ = fight(unit, make("Foe"))
    assert engine.combatant_states["attacker"].current_cooldown == left


def test_scowl_cannot_push_past_the_maximum():
    unit = make("Unit")
    unit.b_slot = skill([effect("SCOWL_STRIKE", "foe", flat=9, strike="first_strike", attacker="unit")])
    foe = make("Foe")
    foe.special = skill([], cooldown=3, **OFF)
    engine, _, _ = fight(unit, foe)
    # 3, 2 after being hit, back to 3 (not 11) before its own attack, 2 after it
    assert engine.combatant_states["defender"].current_cooldown == 2


def test_shackle_counts_penalties():
    """Two penalties: Res Shackle takes 2+4 = 6 Res."""
    unit = make("Unit", WeaponType.TOME)
    unit.b_slot = skill([
        effect("GRANT_STATUS", "foe", status="Res Shackle"),
        effect("GRANT_STATUS", "foe", status="Gravity"),
    ])
    assert fight(unit, make("Foe"))[2] == 300 - 16


def test_colorless_advantage():
    """+20% of 40 Atk against a colorless foe, and -20% on the way back."""
    unit = make("Unit", color=Color.RED)
    unit.b_slot = skill([effect("COLORLESS_ADVANTAGE")])
    _, own, foe = fight(unit, make("Foe", WeaponType.DRAGON, Color.COLORLESS))
    assert (own, foe) == (300 - 2, 300 - 18)


BONUS5 = dict(flat=5, strike="every_strike")


@pytest.mark.parametrize("condition,setup,holds", [
    ({"type": "foe_movement_type", "params": {"types": ["ARMOR"]}}, {}, False),
    ({"not": {"type": "foe_movement_type", "params": {"types": ["ARMOR"]}}}, {}, True),
    ({"type": "special_type", "params": {"types": ["OFF"]}}, {"special": skill([], cooldown=4, **OFF)}, True),
    ({"type": "special_type", "params": {"types": ["OFF"], "target": "foe"}}, {}, False),
    ({"type": "special_accelerated", "params": {}}, {"special": skill([], cooldown=4, **OFF)}, False),
    ({"type": "has_status", "params": {"status": "Dodge"}}, {}, False),
    ({"type": "status_count", "params": {"kind": "penalty", "target": "foe"}}, {}, False),
    ({"type": "weapon_triangle", "params": {"state": "advantage"}}, {"color": Color.BLUE}, False),
    ({"type": "weapon_triangle", "params": {"state": "disadvantage"}}, {"color": Color.GREEN}, False),
])
def test_new_conditions(condition, setup, holds):
    unit = make("Unit")
    for name, value in setup.items():
        setattr(unit, name, value)
    unit.b_slot = skill([effect("FLAT_DAMAGE_STRIKE", conditions=[condition], **BONUS5)])
    foe = make("Foe", color=unit.color)
    assert fight(unit, foe)[2] == 300 - (15 if holds else 10)


def test_special_triggered_gates_after_combat_effects():
    unit = make("Unit")
    unit.b_slot = skill([effect("HEAL_POST_CBT", conditions=[{"type": "special_triggered"}], flat=20)])
    unit.special = skill([], cooldown=2, **OFF)
    assert fight(unit, make("Foe"))[1] == 290
    unit.pre_charge = 2
    assert fight(unit, make("Foe"))[1] == 300


def test_start_of_turn_grants_accept_any_of():
    either = {"any_of": [
        {"type": "ally_within_spaces", "params": {"check": "2_spaces"}},
        {"type": "hp_above_pct", "params": {"threshold": 100}},
    ]}
    unit = make("Unit")
    unit.c_slot = skill([effect("GRANT_VISIBLE_BUFF", conditions=[either], stats={"atk": 6})])
    assert fight(unit, make("Foe"))[2] == 300 - 16
    unit.current_hp = 100
    assert fight(unit, make("Foe"))[2] == 300 - 10


def test_seals_do_not_overwrite_skills_of_the_same_name():
    shared = set(SEAL_DATABASE) & set(SKILL_DATABASE)
    assert shared == {f"{name} {tier}" for name in ("Atk/Def Tempo", "Def/Res Clash") for tier in (1, 2, 3)}
    assert all(SEAL_DATABASE[n].slot == "passive_s" for n in shared)
    assert all(SKILL_DATABASE[n].slot != "passive_s" for n in shared)
