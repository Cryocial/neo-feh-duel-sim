"""
Tests for CombatEngine._compute_counts — the fix for the bug where
bonus_count / penalty_count were never assigned (always 0), so every
counting skill (Change of Fate, Empathy, Dominance) computed against zero.

_compute_counts tallies, per unit, +1 bonus/penalty per status (by
status.type), the ones granted at start of turn included. Visible buffs and
debuffs are not statuses and never count.

These tests drive counts through the full simulate() path, then assert
bonus_count / penalty_count land correctly.
"""

from backend.build import Skill, Unit, Status, StatBlock
from backend.constants import MovementType, WeaponType, Color
from backend.combatcalculator import CombatEngine
from backend.jsonbootupstuff import BONUS_DATABASE


def make_unit(name="U", color=Color.RED):
    return Unit(
        name=name,
        movement_type=MovementType.INFANTRY,
        weapon_type=WeaponType.SWORD,
        color=color,
        hp=40,
        atk=30,
        spd=20,
        defense=20,
        res=20,
    )


def engine_after_counts(attacker, defender):
    """Run simulate far enough that _compute_counts has executed, then read
    the counts off the combatant states. simulate() calls _compute_counts
    near the top, so a full run is fine for reading the resulting counts."""
    eng = CombatEngine(attacker, defender)
    eng.simulate()
    return eng


# ── baseline ──────────────────────────────────────────────────────────────────


def test_no_buffs_counts_zero():
    a, d = make_unit("A"), make_unit("D")
    eng = engine_after_counts(a, d)
    assert eng.combatant_states["attacker"].bonus_count == 0
    assert eng.combatant_states["attacker"].penalty_count == 0
    assert eng.combatant_states["defender"].bonus_count == 0
    assert eng.combatant_states["defender"].penalty_count == 0


# ── visible buffs on the unit ─────────────────────────────────────────────────


def test_visible_buffs_not_counted():
    a = make_unit("A")
    a.visible_buffs = StatBlock(atk=6, spd=6)
    d = make_unit("D")
    eng = engine_after_counts(a, d)
    assert eng.combatant_states["attacker"].bonus_count == 0
    assert eng.combatant_states["attacker"].penalty_count == 0


def test_visible_debuffs_not_counted():
    a = make_unit("A")
    d = make_unit("D")
    d.visible_debuffs = StatBlock(atk=5)
    eng = engine_after_counts(a, d)
    assert eng.combatant_states["defender"].penalty_count == 0
    assert eng.combatant_states["defender"].bonus_count == 0


def test_buffs_and_debuffs_mixed_not_counted():
    a = make_unit("A")
    a.visible_buffs = StatBlock(atk=6, defense=6, res=6)
    a.visible_debuffs = StatBlock(spd=4)
    d = make_unit("D")
    eng = engine_after_counts(a, d)
    assert eng.combatant_states["attacker"].bonus_count == 0
    assert eng.combatant_states["attacker"].penalty_count == 0


# ── active statuses ───────────────────────────────────────────────────────────


def test_bonus_status_counted():
    a = make_unit("A")
    a.active_statuses.append(Status(name="Some Bonus", type="bonus", effects=[]))
    d = make_unit("D")
    eng = engine_after_counts(a, d)
    assert eng.combatant_states["attacker"].bonus_count == 1


def test_penalty_status_counted():
    a = make_unit("A")
    d = make_unit("D")
    d.active_statuses.append(Status(name="Some Penalty", type="penalty", effects=[]))
    eng = engine_after_counts(a, d)
    assert eng.combatant_states["defender"].penalty_count == 1


def test_statuses_and_visible_combine():
    a = make_unit("A")
    a.visible_buffs = StatBlock(atk=6)  # not counted
    a.active_statuses.append(Status(name="B", type="bonus", effects=[]))  # +1 bonus
    a.active_statuses.append(Status(name="P", type="penalty", effects=[]))  # +1 penalty
    d = make_unit("D")
    eng = engine_after_counts(a, d)
    assert eng.combatant_states["attacker"].bonus_count == 1
    assert eng.combatant_states["attacker"].penalty_count == 1


# ── statuses granted at start of turn ─────────────────────────────────────────


def dark_emblem_granter():
    """A C-slot skill granting its unit Dark Emblem (Atk/Spd/Def/Res+5) at
    start of turn."""
    return Skill(
        name="Test Grant",
        slot="passive_c",
        might=0,
        slaying=0,
        cooldown=0,
        visible_stats=StatBlock(),
        effects=[
            {
                "effect": "GRANT_STATUS",
                "target": "self",
                "params": {"status": "Dark Emblem"},
                "conditions": [],
            }
        ],
        allowed_movement_types=[],
        allowed_weapon_types=[],
    )


def test_granted_status_acts_like_one_the_unit_already_had():
    """It counts and its effects apply, on both sides. A unit that already has
    the status isn't given a second copy."""
    a, d = make_unit("A"), make_unit("D")
    a.c_slot = d.c_slot = dark_emblem_granter()
    eng = engine_after_counts(a, d)
    for state in eng.combatant_states.values():
        assert state.bonus_count == 1
        assert state.combat_stats.atk == 35  # 30 + 5

    a.active_statuses.append(BONUS_DATABASE["Dark Emblem"])
    state = engine_after_counts(a, d).combatant_states["attacker"]
    assert state.bonus_count == 1
    assert state.combat_stats.atk == 35
