"""
OFF_FROZEN / DEF_FROZEN - shift the Spd threshold for the natural follow-up.

The requirement becomes:

    spd_diff >= 5 - off_frozen + def_frozen

Both are read from the unit's OWN strike-sequence list (OFF_FROZEN granted
there makes its follow-up easier, DEF_FROZEN inflicted there makes it harder),
and both are resolved through _resolve_formula, so they carry a magnitude
rather than being presence flags.

A formula reads the side the effect comes from: the wielder for a weapon (see
test_book10_skill_fixes for Bitter Winter), the inflicted unit for [Frozen].
"""

import pytest

from backend.combatcalculator import CombatEngine
from backend.jsonbootupstuff import PENALTY_DATABASE
from conftest import order_unit, seq_status, dealt_to_defender


def test_off_frozen_lowers_the_follow_up_threshold():
    """OFF_FROZEN 5 makes the requirement `spd_diff >= 5 - 5 = 0`, so equal Spd
    is now enough for a natural follow-up."""
    attacker = order_unit("A", spd=20)
    attacker.active_statuses.append(seq_status("OFF_FROZEN", {"flat": 5}))
    result = CombatEngine(attacker, order_unit("D", spd=20)).simulate()
    assert dealt_to_defender(result) == 40


def test_def_frozen_raises_the_follow_up_threshold():
    """DEF_FROZEN 5 makes the requirement `spd_diff >= 5 + 5 = 10`, so a +5 Spd
    lead is no longer enough."""
    attacker = order_unit("A", spd=25)
    attacker.active_statuses.append(seq_status("DEF_FROZEN", {"flat": 5}))
    result = CombatEngine(attacker, order_unit("D", spd=20)).simulate()
    assert dealt_to_defender(result) == 20


def test_frozen_effects_cancel_each_other():
    """`5 - off + def` with both at 5 returns the threshold to the usual 5."""
    attacker = order_unit("A", spd=25)
    attacker.active_statuses.append(seq_status("OFF_FROZEN", {"flat": 5}))
    attacker.active_statuses.append(seq_status("DEF_FROZEN", {"flat": 5}))
    result = CombatEngine(attacker, order_unit("D", spd=20)).simulate()
    assert dealt_to_defender(result) == 40


# [Frozen]: X = 10, + twice the foe's Def lead over the inflicted unit. The foe
# has 20 Spd in all of these.
FROZEN_CASES = "frozen_def, foe_def, x", [(20, 30, 30), (30, 20, 10)]


def frozen_unit(**stats):
    unit = order_unit("Frozen", **stats)
    unit.active_statuses.append(PENALTY_DATABASE["Frozen"])
    return unit


@pytest.mark.parametrize(*FROZEN_CASES)
def test_frozen_eases_the_foes_follow_up(frozen_def, foe_def, x):
    """The foe follows up while it is at most X - 5 slower."""
    for slower, hits in ((x - 5, 2), (x - 4, 1)):
        unit = frozen_unit(spd=20 + slower, defense=frozen_def)
        result = CombatEngine(order_unit("Foe", defense=foe_def), unit).simulate()
        assert dealt_to_defender(result) == hits * (40 - frozen_def)


@pytest.mark.parametrize(*FROZEN_CASES)
def test_frozen_hinders_the_inflicted_unit(frozen_def, foe_def, x):
    """The inflicted unit needs X + 5 more Spd to follow up."""
    for faster, hits in ((x + 5, 2), (x + 4, 1)):
        unit = frozen_unit(spd=20 + faster, defense=frozen_def)
        result = CombatEngine(unit, order_unit("Foe", defense=foe_def)).simulate()
        assert dealt_to_defender(result) == hits * (40 - foe_def)
