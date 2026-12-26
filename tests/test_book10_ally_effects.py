"""
Book X skills that support allies: the entries real skills carry for the ally
in combat ("ally") and the foe it fights ("enemy").

Setup: the attacker (40 Atk) hits a 20 Def foe once, for 20. The giver never fights;
only its one skill can change the result. The attacker is on (3, 3), its foe
on (3, 4).
"""

import pytest

from backend.build import StatBlock, Unit
from backend.combatcalculator import CombatEngine
from backend.constants import Color, MovementType, WeaponType
from backend.jsonbootupstuff import BONUS_DATABASE, SKILL_DATABASE

SLOTS = {"passive_a": "a_slot", "passive_b": "b_slot", "passive_c": "c_slot",
         "weapon": "weapon"}


def make_unit(name, position, atk=40, spd=10, res=20):
    unit = Unit(
        name=name, movement_type=MovementType.INFANTRY, weapon_type=WeaponType.SWORD,
        color=Color.COLORLESS, hp=100, atk=atk, spd=spd, defense=20, res=res,
    )
    unit.position = position
    return unit


def damage(skill_name, giver_at=(3, 0), giver_res=20, status=None, foe_bonus=None):
    skill = SKILL_DATABASE[skill_name]
    giver = make_unit("Giver", giver_at, res=giver_res)
    setattr(giver, SLOTS[skill.slot], skill)
    attacker = make_unit("A", (3, 3))
    attacker.allies.append(giver)
    if status:
        attacker.active_statuses.append(BONUS_DATABASE[status])
    foe = make_unit("D", (3, 4), atk=0, spd=20)
    if foe_bonus:
        foe.visible_buffs = StatBlock(**foe_bonus)
    return 100 - CombatEngine(attacker, foe).simulate()["defender_final_hp"]


NEAR, NEAR_FOE_ONLY, NEAR_ALLY_ONLY, FAR = (3, 0), (0, 5), (0, 2), (6, 0)


@pytest.mark.parametrize("giver_at, expected", [
    (NEAR, 30), (NEAR_ALLY_ONLY, 30), (NEAR_FOE_ONLY, 20), (FAR, 20),
])
def test_dual_support_4_reaches_allies_near_the_giver(giver_at, expected):
    """Atk/Spd+5 and +5 damage."""
    assert damage("Dual Support 4", giver_at) == expected


@pytest.mark.parametrize("giver_at, expected", [
    (NEAR, 29), (NEAR_FOE_ONLY, 29), (NEAR_ALLY_ONLY, 20), (FAR, 20),
])
def test_strat_assault_4_reaches_foes_near_the_giver(giver_at, expected):
    """Def-4 on the foe and +5 damage taken, both measured to the foe."""
    assert damage("Strat Assault 4", giver_at) == expected


def test_crux_ploy_makes_the_foe_suffer_a_follow_up():
    """Def-4, two hits of 24; out of range one hit of 20."""
    assert damage("S/D Crux: Ploy", NEAR_FOE_ONLY) == 48
    assert damage("S/D Crux: Ploy", NEAR_ALLY_ONLY) == 20


def test_detect_aerial_compares_the_givers_res():
    """"Foes on the map with Res < unit's Res": Def-5 and +10 damage, anywhere."""
    assert damage("A/D Detect Aerial", FAR, giver_res=21) == 35
    assert damage("A/D Detect Aerial", FAR, giver_res=20) == 20


def test_union_only_helps_allies_with_the_status():
    """+3 damage for the ally itself, as no other Union allies are entered."""
    assert damage("Spd/Def Union", FAR, status="Union") \
        == damage("I'll Soar Higher!", FAR, status="Union") + 3
    assert damage("Spd/Def Union", FAR) == 20


def test_true_love_turns_the_foes_bonuses_against_it():
    """Def+6 on the foe: it hits for 14 bare. Def-5, then Def-6 more. The Atk+6
    also becomes the ally's: 40 + 6 - (26 - 5 - 6) = 31."""
    bonus = {"atk": 6, "defense": 6}
    assert damage("True Love", FAR, foe_bonus=bonus) == 14
    assert damage("True Love", NEAR, foe_bonus=bonus) == 31


def test_sister_hagoita_gives_allies_its_atk_and_not_the_holder():
    """"Grants Atk/Spd+5 to allies within 3 spaces of unit"."""
    assert damage("Sister Hagoita", NEAR) == 25
    boosts = [
        e["params"]["stats"] for e in SKILL_DATABASE["Sister Hagoita"].effects
        if e["effect"] == "STAT_BOOST" and e["target"] == "self"
    ]
    assert boosts == [["atk", "spd", "defense", "res"]]
