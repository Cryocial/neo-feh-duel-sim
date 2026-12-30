"""
SCOWL_STRIKE's formula reads the side the effect comes from: the wielder for a
weapon, the inflicted unit for a debuff.

X here is a tenth of that side's Def lead. The foe's cooldown goes 3, 2 (hit),
+X before its attack, -1 for it.
"""

import pytest

from backend.build import Skill, StatBlock, Status
from backend.combatcalculator import CombatEngine
from backend.constants import SpecialType
from conftest import order_unit


def scowl(target):
    return {
        "effect": "SCOWL_STRIKE", "target": target, "conditions": [],
        "params": {"formula": "visible_stat_lead", "stat": "defense", "multiplier": 0.1,
                   "strike": "first_strike", "attacker": "unit"},
    }


def skill(slot, effects=(), **overrides):
    return Skill(
        name="Test", slot=slot, might=0, slaying=0, visible_stats=StatBlock(),
        effects=list(effects), allowed_movement_types=[], allowed_weapon_types=[],
        **{"cooldown": 0, **overrides},
    )


def foe_cooldown(unit, foe):
    foe.special = skill("special", cooldown=5, special_type=SpecialType.OFF)
    foe.pre_charge = 2
    engine = CombatEngine(unit, foe)
    engine.simulate()
    return engine.combatant_states["defender"].current_cooldown


@pytest.mark.parametrize("unit_def, foe_def, x", [(40, 20, 2), (20, 40, 0)])
def test_a_weapon_reads_its_wielder(unit_def, foe_def, x):
    unit = order_unit("Unit", defense=unit_def)
    unit.weapon = skill("weapon", [scowl("foe")])
    assert foe_cooldown(unit, order_unit("Foe", defense=foe_def)) == 1 + x


@pytest.mark.parametrize("unit_def, foe_def, x", [(20, 40, 2), (40, 20, 0)])
def test_a_debuff_reads_the_inflicted_unit(unit_def, foe_def, x):
    foe = order_unit("Foe", defense=foe_def)
    foe.active_statuses.append(Status(name="Test", type="penalty", effects=[scowl("self")]))
    assert foe_cooldown(order_unit("Unit", defense=unit_def), foe) == 1 + x
