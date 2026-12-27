"""
End-to-end tests for the start of turn: grants are distributed and applied
first, so every other effect and condition sees them.

    grants -> SOT_GRANT -> apply -> count -> other effects -> STATIC -> ...
"""

import pytest

from backend.build import Unit, Skill, StatBlock, Status
from backend.constants import MovementType, WeaponType, Color
from backend.combatcalculator import CombatEngine
from backend.effects import build_effect
from backend.jsonbootupstuff import BONUS_DATABASE


def make_unit(name, res=20, **stats):
    base = dict(hp=40, atk=30, spd=20, defense=20, res=res)
    base.update(stats)
    return Unit(
        name=name,
        movement_type=MovementType.INFANTRY,
        weapon_type=WeaponType.SWORD,
        color=Color.RED,
        **base,
    )


def atk_ploy_skill():
    """A C-slot 'Atk Ploy': inflicts Atk-5 on the foe at start of turn."""
    return Skill(
        name="Atk Ploy",
        slot="c_slot",
        might=0,
        slaying=0,
        cooldown=0,
        visible_stats=StatBlock(),
        effects=[
            {
                "effect": "INFLICT_VISIBLE_DEBUFF",
                "target": "foe",
                "params": {"stats": {"atk": 5}},
                "conditions": [],
            }
        ],
        allowed_movement_types=[],
        allowed_weapon_types=[],
    )


def self_hone_skill(stats, slot="c_slot"):
    """A 'Self Hone': unconditionally grants the given visible stats to the
    unit at start of turn."""
    return Skill(
        name="Self Hone",
        slot=slot,
        might=0,
        slaying=0,
        cooldown=0,
        visible_stats=StatBlock(),
        effects=[
            {
                "effect": "GRANT_VISIBLE_BUFF",
                "target": "self",
                "params": {"stats": stats},
                "conditions": [],
            }
        ],
        allowed_movement_types=[],
        allowed_weapon_types=[],
    )


def run(attacker, defender):
    eng = CombatEngine(attacker, defender)
    eng.simulate()
    return eng


# ── Ploy debuff ───────────────────────────────────────────────────────────────


def test_ploy_inflicts_debuff():
    attacker = make_unit("A", res=30)
    attacker.c_slot = atk_ploy_skill()
    defender = make_unit("D", res=20)

    eng = run(attacker, defender)
    def_state = eng.combatant_states["defender"]

    # foe's Atk debuff should be 5
    assert def_state.visible_debuffs.atk == 5
    # and visible_stats reflects it: 30 base atk - 5 = 25
    assert def_state.visible_stats.atk == 25


def test_ploy_debuff_is_not_a_penalty_status():
    attacker = make_unit("A", res=30)
    attacker.c_slot = atk_ploy_skill()
    defender = make_unit("D", res=20)

    eng = run(attacker, defender)
    # penalty_count counts penalty statuses only, not visible debuffs
    assert eng.combatant_states["defender"].penalty_count == 0


# ── a self-targeted grant (Hone-style) ────────────────────────────────────────


def test_self_visible_grant():
    """A start-of-turn self buff lands in the unit's own visible_buffs and
    shows in visible_stats."""
    attacker = make_unit("A")
    attacker.c_slot = self_hone_skill({"atk": 6, "spd": 6})
    defender = make_unit("D")

    eng = run(attacker, defender)
    atk_state = eng.combatant_states["attacker"]
    assert atk_state.visible_buffs.atk == 6
    assert atk_state.visible_buffs.spd == 6
    assert atk_state.visible_stats.atk == 36  # 30 + 6
    # visible buffs are not bonus statuses
    assert atk_state.bonus_count == 0


# ── everything else sees what was granted ─────────────────────────────────────


def skill(name, slot, effects):
    return Skill(
        name=name, slot=slot, might=0, slaying=0, cooldown=0,
        visible_stats=StatBlock(), effects=effects,
        allowed_movement_types=[], allowed_weapon_types=[],
    )


def atk_boost(condition):
    return {
        "effect": "STAT_BOOST", "target": "self",
        "params": {"stats": ["atk"], "flat": 10}, "conditions": [condition],
    }


def grant_status(name):
    return {"effect": "GRANT_STATUS", "target": "self",
            "params": {"status": name}, "conditions": []}


def test_visible_stat_check_sees_the_grants():
    """15 Res + 6 granted beats 20, so the in-combat boost applies."""
    attacker = make_unit("A", res=15)
    attacker.a_slot = skill("Res check", "a", [
        atk_boost({"type": "visible_stat_check", "params": {"stat": "res"}})
    ])
    defender = make_unit("D", res=20)

    assert run(attacker, defender).combatant_states["attacker"].combat_stats.atk == 30
    attacker.c_slot = self_hone_skill({"res": 6})
    assert run(attacker, defender).combatant_states["attacker"].combat_stats.atk == 40


@pytest.mark.parametrize("transformed,atk", [(False, 30), (True, 40)])
def test_static_conditions_of_a_granted_status_are_checked(monkeypatch, transformed, atk):
    status = Status(name="Test Status", type="bonus", effects=[
        atk_boost({"type": "is_transformed", "params": {}})
    ])
    monkeypatch.setitem(BONUS_DATABASE, status.name, status)
    attacker = make_unit("A")
    attacker.is_transformed = transformed
    attacker.c_slot = skill("Granter", "c", [grant_status(status.name)])

    state = run(attacker, make_unit("D")).combatant_states["attacker"]
    assert state.combat_stats.atk == atk


def test_a_granted_status_can_give_a_style(monkeypatch):
    status = Status(name="Test Style", type="bonus", grants_style=True, effects=[
        atk_boost({"type": "style_enabled", "params": {}})
    ])
    monkeypatch.setitem(BONUS_DATABASE, status.name, status)
    attacker = make_unit("A")
    attacker.style_enabled = True
    attacker.c_slot = skill("Granter", "c", [grant_status(status.name)])

    state = run(attacker, make_unit("D")).combatant_states["attacker"]
    assert state.nb_styles == 1
    assert state.combat_stats.atk == 40


# ── grants from allies ────────────────────────────────────────────────────────


def test_grants_from_an_ally_land():
    """An ally's Hone reaches the unit and its Ploy the foe. What the ally
    grants itself stays with it."""
    def buff(effect, target, stats):
        return {"effect": effect, "target": target,
                "params": {"stats": stats}, "conditions": []}

    ally = make_unit("Ally")
    ally.c_slot = skill("Support", "c", [
        buff("GRANT_VISIBLE_BUFF", "ally", {"atk": 6}),
        buff("GRANT_VISIBLE_BUFF", "self", {"spd": 6}),
        buff("INFLICT_VISIBLE_DEBUFF", "enemy", {"defense": 5}),
    ])
    attacker = make_unit("A")
    attacker.allies.append(ally)

    states = run(attacker, make_unit("D")).combatant_states
    assert states["attacker"].visible_buffs == StatBlock(atk=6)
    assert states["defender"].visible_debuffs == StatBlock(defense=5)


def test_grants_preset_in_ally_effects_land():
    attacker = make_unit("A")
    attacker.ally_effects.append(build_effect(
        {"effect": "GRANT_VISIBLE_BUFF", "target": "ally", "params": {"stats": {"atk": 6}}},
        applied_by="ally",
    ))
    assert run(attacker, make_unit("D")).combatant_states["attacker"].visible_buffs.atk == 6


@pytest.mark.parametrize("granted", [False, True])
def test_a_status_cannot_hold_a_grant(monkeypatch, granted):
    """Whether the unit came with it or was granted it this turn."""
    status = Status(name="Test Status", type="bonus", effects=[grant_status("Dodge")])
    monkeypatch.setitem(BONUS_DATABASE, status.name, status)
    attacker = make_unit("A")
    if granted:
        attacker.c_slot = skill("Granter", "c", [grant_status(status.name)])
    else:
        attacker.active_statuses.append(status)
    with pytest.raises(ValueError, match="only a skill can hold"):
        run(attacker, make_unit("D"))
