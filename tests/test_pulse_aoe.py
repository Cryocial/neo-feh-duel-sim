"""
PULSE_AOE: "grants Special cooldown count-X to unit before Special triggers
before combat". It brings the cooldown to 0 at the lowest.
"""

import pytest

from backend.build import Skill, StatBlock, Status
from backend.combatcalculator import CombatEngine
from backend.constants import SpecialType
from conftest import dealt_to_defender, order_unit


def pulse(amount):
    return Status(name=f"Pulse {amount}", type="bonus", effects=[
        {"effect": "PULSE_AOE", "target": "self", "params": {"flat": amount}, "conditions": []},
    ])


def charging_unit(special_type, effects=(), cooldown=3, charged=0):
    unit = order_unit("A")
    unit.special = Skill(
        name="Special", slot="special", might=0, slaying=0, cooldown=cooldown,
        visible_stats=StatBlock(), allowed_movement_types=[], allowed_weapon_types=[],
        special_type=special_type, effects=list(effects),
    )
    unit.max_cooldown, unit.pre_charge = cooldown, charged
    return unit


@pytest.mark.parametrize("amounts, left", [
    ([], 1),
    ([1], 0),
    ([2], 0),
    ([1, 2], 0),
])
def test_the_cooldown_enters_combat_at_0_or_more(amounts, left):
    """One count left on the Special before the pulse."""
    unit = charging_unit(SpecialType.OFF, charged=2)
    unit.active_statuses.extend(pulse(a) for a in amounts)

    engine = CombatEngine(unit, order_unit("D"))
    engine.simulate()

    assert engine.combatant_states["attacker"].cd_start_of_cbt == left


@pytest.mark.parametrize("amount, damage", [(1, 20), (2, 40), (3, 40)])
def test_a_pulse_can_ready_an_area_of_effect_special(amount, damage):
    """Two counts left: a pulse of 2 or more adds the Special's 20 to the hit's 20."""
    strike_first = {"effect": "TRIGGER_AOE", "target": "self", "params": {"coefficient": 1}, "conditions": []}
    unit = charging_unit(SpecialType.AOE, [strike_first], charged=1)
    unit.active_statuses.append(pulse(amount))

    assert dealt_to_defender(CombatEngine(unit, order_unit("D")).simulate()) == damage
