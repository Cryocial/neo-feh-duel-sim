"""
Several Great Talent grants on one unit: +5 up to 5 and +5 up to 10 give 10,
whatever slot each one is in. Single grants are in test_great_talent.py.
"""

from itertools import permutations

import pytest

from backend.build import Skill, StatBlock
from backend.combatcalculator import CombatEngine
from conftest import dealt_to_defender, order_unit

SLOTS = ("weapon", "a_slot", "c_slot")


def grant(effect, amount, cap):
    params = {"stats": {"atk": amount}}
    if cap is not None:
        params["max"] = cap
    return Skill(
        name=f"+{amount} up to {cap}", slot="c", might=0, slaying=0, cooldown=0,
        visible_stats=StatBlock(), allowed_movement_types=[], allowed_weapon_types=[],
        effects=[{"effect": effect, "target": "self", "params": params, "conditions": []}],
    )


@pytest.mark.parametrize("effect", ["GRANT_GREAT_TALENT", "GRANT_GREAT_TALENT_POST_CBT"])
@pytest.mark.parametrize("start, grants, total", [
    (0, [(5, 5), (5, 10)], 10),
    (0, [(2, 10), (2, 10)], 4),
    (3, [(5, 5), (5, 10)], 10),
    (7, [(5, 5), (2, 10)], 9),
    (0, [(5, 5), (5, 10), (2, None)], 12),
])
def test_the_total_does_not_depend_on_the_slots(effect, start, grants, total):
    """The lowest cap goes first: 3 raised to 5, then to 10. A unit at 7 is
    already past a cap of 5 and only gets the +2. No cap adds on top."""
    for order in permutations(grants):
        unit = order_unit("A")
        unit.great_talent = StatBlock(atk=start)
        for slot, (amount, cap) in zip(SLOTS, order):
            setattr(unit, slot, grant(effect, amount, cap))
        engine = CombatEngine(unit, order_unit("D"))
        result = engine.simulate()

        assert engine.combatant_states["attacker"].great_talent_total.atk == total, order
        in_this_fight = total if effect == "GRANT_GREAT_TALENT" else start
        assert dealt_to_defender(result) == 20 + in_this_fight, order
