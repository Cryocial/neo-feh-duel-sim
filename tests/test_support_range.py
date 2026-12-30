"""
How far an ally's skill reaches, measured from the ally that has it.

    "to allies within 3 spaces of unit"                        {"spaces": 3}
    "foes within 3 rows or 3 columns centered on unit"         {"rows_cols": 3}
    "within 5 spaces of unit and 3 rows or 3 columns ..."      both keys
    "allies on the map"                                        no range

A Drive is measured to the unit it supports, a Crux to that unit's foe.

Setup: the 40 Atk attacker deals 20 to a 20 Def foe, or 26 with +6 Atk or -6
Def. The attacker stands on (3, 3) and its foe right above it on (3, 4).
"""

import pytest

from backend.build import Skill, StatBlock, Unit
from backend.combatcalculator import CombatEngine
from backend.constants import Color, MovementType, WeaponType
from backend.effects import validate_effect_desc


def make_unit(name, position=None, atk=40, hp=100):
    unit = Unit(
        name=name, movement_type=MovementType.INFANTRY, weapon_type=WeaponType.SWORD,
        color=Color.COLORLESS, hp=hp, atk=atk, spd=10, defense=20, res=20,
    )
    unit.position = position
    return unit


def drive(reach):
    return support("STAT_BOOST", "ally", "atk", reach)


def crux(reach):
    return support("STAT_DAUNT", "enemy", "defense", reach)


def support(kind, target, stat, reach):
    desc = {
        "effect": kind, "target": target,
        "params": {"stats": [stat], "flat": 6}, "conditions": [],
    }
    if reach is not None:
        desc["range"] = reach
    return desc


def reaches(effect, giver_at, attacker_at=(3, 3), foe_at=(3, 4)):
    giver = make_unit("Giver", giver_at)
    giver.c_slot = Skill(
        name="Support", slot="c", might=0, slaying=0, cooldown=0,
        visible_stats=StatBlock(), effects=[effect],
        allowed_movement_types=[], allowed_weapon_types=[],
    )
    attacker = make_unit("A", attacker_at)
    attacker.allies.append(giver)
    result = CombatEngine(attacker, make_unit("D", foe_at, atk=0)).simulate()
    dealt = 100 - result["defender_final_hp"]
    assert dealt in (20, 26)
    return dealt == 26


@pytest.mark.parametrize("giver_at, expected", [
    ((3, 0), True),      # 3 spaces in a line
    ((1, 2), True),      # 2 + 1
    ((1, 1), False),     # 2 + 2
    ((7, 3), False),     # 4 in a line
])
def test_a_drive_within_3_spaces_is_measured_to_the_supported_unit(giver_at, expected):
    assert reaches(drive({"spaces": 3}), giver_at) is expected


@pytest.mark.parametrize("giver_at, expected", [
    ((3, 0), True),      # same column
    ((4, 0), True),      # next column over
    ((0, 2), True),      # next row over, far away
    ((5, 1), False),     # 2 columns and 2 rows away
])
def test_3_rows_or_3_columns_is_one_line_each_side(giver_at, expected):
    assert reaches(drive({"rows_cols": 3}), giver_at) is expected


def test_5_rows_or_5_columns_is_two_lines_each_side():
    assert reaches(drive({"rows_cols": 5}), (5, 1)) is True
    assert reaches(drive({"rows_cols": 5}), (6, 0)) is False


@pytest.mark.parametrize("giver_at, expected", [
    ((3, 6), True),      # 3 spaces, same column
    ((3, 9), False),     # same column, 6 spaces
    ((5, 5), False),     # 4 spaces, 2 columns and 2 rows away
])
def test_5_spaces_and_3_rows_or_3_columns_needs_both(giver_at, expected):
    assert reaches(drive({"spaces": 5, "rows_cols": 3}), giver_at) is expected


def test_a_crux_is_measured_to_the_foe():
    """(0, 5) is 1 row from the foe and 2 from the attacker."""
    assert reaches(crux({"rows_cols": 3}), (0, 5)) is True
    assert reaches(drive({"rows_cols": 3}), (0, 5)) is False


def test_to_measures_the_range_to_the_other_unit():
    """"Foes within 3 rows or 3 columns ... suffer +10 damage" sits on the ally
    but asks where the foe is. (0, 5) is near the foe only, (0, 2) the ally only."""
    near_foe = {"rows_cols": 3, "to": "enemy"}
    near_ally = {"rows_cols": 3, "to": "ally"}

    assert reaches(drive(near_foe), (0, 5)) is True
    assert reaches(drive(near_foe), (0, 2)) is False
    assert reaches(crux(near_ally), (0, 5)) is False
    assert reaches(crux(near_ally), (0, 2)) is True


def test_an_effect_without_a_range_reaches_the_whole_map():
    assert reaches(drive(None), (0, 0), attacker_at=(5, 6), foe_at=(5, 7)) is True


def test_a_support_counts_when_the_units_are_not_placed():
    assert reaches(drive({"spaces": 2}), None) is True
    assert reaches(drive({"spaces": 2}), (0, 0), attacker_at=None) is True


@pytest.mark.parametrize("change", [
    {"range": {"spaces": 0}},
    {"range": {"rows_cols": 4}},
    {"range": {}},
    {"range": {"tiles": 2}},
    {"range": 3},
    {"range": {"to": "enemy"}},
    {"range": {"spaces": 2, "to": "foe"}},
    {"target": "self"},
])
def test_a_malformed_range_is_rejected(change):
    desc = {**drive({"spaces": 2}), **change}

    assert any("range" in problem for problem in validate_effect_desc(desc))
