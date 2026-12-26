"""
Params that Appendix D lists for a condition and that pick whose side, or which
number, it checks.

The HP checks run through a fight: sword infantry, 200 HP, 40 Atk, 20 Def, equal
Spd, so the unit's one hit deals 20, plus 7 when the condition holds. The other
two are evaluated on their own.
"""

import pytest

from backend.build import Status
from backend.combatcalculator import CombatEngine
from backend.conditions import _evaluate_potent_patience, _evaluate_spaces_moved
from conftest import make_state, order_unit


def holds(condition, params, unit, foe):
    unit.active_statuses.append(Status(name="Gated +7", type="bonus", effects=[{
        "effect": "FLAT_DAMAGE_STRIKE",
        "target": "self",
        "params": {"flat": 7, "strike": "every_strike"},
        "conditions": [{"type": condition, "params": params}],
    }]))
    foe_hp = foe.current_hp
    dealt = foe_hp - CombatEngine(unit, foe).simulate()["defender_final_hp"]
    assert dealt in (20, 27)
    return dealt == 27


@pytest.mark.parametrize("key", ["unit", "target"])
@pytest.mark.parametrize("who, above, below", [("self", True, False), ("foe", False, True)])
def test_hp_conditions_read_the_side_they_name(key, who, above, below):
    """The unit is at 80% HP, the foe at 25%."""
    for condition, expected in (("hp_above_pct", above), ("hp_below_pct", below)):
        unit, foe = order_unit("U"), order_unit("F")
        unit.current_hp, foe.current_hp = 160, 50
        assert holds(condition, {key: who, "threshold": 50}, unit, foe) is expected


@pytest.mark.parametrize("target, when_unit_starts, when_foe_starts", [
    ("self", True, False),
    ("foe", False, True),
    ("either", True, True),
    ("initiator", True, True),
    (None, True, True),
])
def test_spaces_moved_reads_the_side_it_names(target, when_unit_starts, when_foe_starts):
    """Only the unit that starts combat has moved, 3 spaces here."""
    params = {"min_spaces": 1} if target is None else {"min_spaces": 1, "target": target}
    for unit_starts, expected in ((True, when_unit_starts), (False, when_foe_starts)):
        unit = make_state(order_unit("U"), spaces_moved=3 if unit_starts else 0)
        foe = make_state(order_unit("F"), spaces_moved=0 if unit_starts else 3)
        unit.is_initiator, foe.is_initiator = unit_starts, not unit_starts
        assert _evaluate_spaces_moved(params)(unit, foe) is expected


@pytest.mark.parametrize("params, spd, expected", [
    ({}, 30, True),
    ({}, 29, False),
    ({"spd_threshold": 40}, 40, True),
    ({"spd_threshold": 40}, 39, False),
    ({"spd_threshold": 25}, 25, True),
])
def test_patience_reads_its_spd_threshold(params, spd, expected):
    unit, foe = make_state(order_unit("U", spd=spd)), make_state(order_unit("F"))
    assert _evaluate_potent_patience(params)(unit, foe) is expected
