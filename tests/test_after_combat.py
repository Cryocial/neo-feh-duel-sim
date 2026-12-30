"""
After-combat healing and damage (HEAL_POST_CBT / DAMAGE_POST_CBT), resolved
in _resolve_after_combat once the strike loop is over.

Rules verified:
  - a unit at 0 HP or below stays dead: its HP is left as is (overkill stays
    negative), and no after-combat heal or damage touches it
  - the effects a dead unit's side put on the survivor don't fire (Poison
    Strike: "does not activate if the initiating unit is defeated"), unless
    flagged even_if_user_defeated, whatever their type ("if unit attacked"
    effects such as Pain or Essence Drain don't need their user to survive)
  - the survivor's own after-combat effects still fire
  - DAMAGE_POST_CBT hits the unit holding it, so Poison Strike sits on the
    foe (target "foe"), and it floors at 1 HP
  - "if unit attacked" (unit_attacked, checked once the strike loop is over)
    needs the unit to have struck: Pain lands when its user attacked and then
    died, not when its user died before its turn or couldn't counter

Setup: same colour, both melee, equal Spd, so the exchange is at most one
strike each. In the fight both survive, the attacker (40 Atk) hits the 20-Def
defender for 20 and the 25-Atk defender counters for 5. In the kill, the
attacker (80 Atk) one-shots a 30 HP, 0-Def defender, who ends at -50 and never
counters. In the counter kill, a 10 HP attacker hits the 40-Atk defender for 20
and dies to the 20-damage counter, ending at -10. A bow defender can't counter
the sword attacker at all.
"""

import pytest

from backend.build import Status, Unit
from backend.combatcalculator import CombatEngine
from backend.constants import Color, MovementType, WeaponType


UNIT_ATTACKED = {"type": "unit_attacked", "params": {}}


def make_unit(name, hp=50, atk=40, spd=10, defense=20, res=20, weapon=WeaponType.SWORD):
    return Unit(
        name=name,
        movement_type=MovementType.INFANTRY,
        weapon_type=weapon,
        color=Color.RED,
        hp=hp,
        atk=atk,
        spd=spd,
        defense=defense,
        res=res,
    )


def after_combat(effect, target, amount, conditions=(), **params):
    return Status(
        name=f"{effect} {target} {amount}",
        type="bonus",
        effects=[
            {
                "effect": effect,
                "target": target,
                "params": {"flat": amount, **params},
                "conditions": list(conditions),
            }
        ],
    )


def poison_strike(amount):
    """Held by one unit, damages the OTHER after combat."""
    return after_combat("DAMAGE_POST_CBT", "foe", amount)


def recoil(amount):
    """Fury-style: damages its own holder after combat."""
    return after_combat("DAMAGE_POST_CBT", "self", amount)


def heal(amount):
    return after_combat("HEAL_POST_CBT", "self", amount)


def pain(amount):
    """After combat, if unit attacked, deals damage to foe, even if unit died."""
    return after_combat(
        "DAMAGE_POST_CBT",
        "foe",
        amount,
        conditions=[UNIT_ATTACKED],
        even_if_user_defeated=True,
    )


def kill(attacker_status=None, defender_status=None):
    attacker = make_unit("A", atk=80)
    defender = make_unit("D", hp=30, defense=0)
    if attacker_status:
        attacker.active_statuses.append(attacker_status)
    if defender_status:
        defender.active_statuses.append(defender_status)
    return CombatEngine(attacker, defender).simulate()


def countered_to_death(attacker_status):
    attacker = make_unit("A", hp=10)
    attacker.active_statuses.append(attacker_status)
    return CombatEngine(attacker, make_unit("D", atk=40)).simulate()


# ── both survive ─────────────────────────────────────────────────────────────


def test_after_combat_heal_and_damage_land_when_both_survive():
    attacker = make_unit("A")
    attacker.current_hp = 20
    attacker.active_statuses += [heal(10), poison_strike(7)]
    defender = make_unit("D", atk=25)

    result = CombatEngine(attacker, defender).simulate()

    assert result["attacker_final_hp"] == 20 - 5 + 10
    assert result["defender_final_hp"] == 50 - 20 - 7


def test_after_combat_damage_floors_at_1_hp():
    attacker = make_unit("A")
    attacker.active_statuses.append(recoil(100))

    result = CombatEngine(attacker, make_unit("D", atk=25)).simulate()

    assert result["attacker_final_hp"] == 1


# ── a unit at 0 HP stays dead ────────────────────────────────────────────────


def test_overkill_stays_negative_through_the_killers_after_combat_damage():
    """Without the death check, the 1 HP floor would bring the foe back at 1 HP."""
    assert kill(attacker_status=poison_strike(7))["defender_final_hp"] == -50


def test_a_dead_unit_is_not_healed_after_combat():
    assert kill(defender_status=heal(10))["defender_final_hp"] == -50


def test_a_dead_units_after_combat_damage_does_not_fire():
    assert kill(defender_status=poison_strike(7))["attacker_final_hp"] == 50


def test_the_survivors_own_after_combat_damage_still_fires():
    result = kill(attacker_status=recoil(7))

    assert result["attacker_final_hp"] == 50 - 7
    assert result["defender_final_hp"] == -50


@pytest.mark.parametrize(
    "effect,change", [("DAMAGE_POST_CBT", -10), ("HEAL_POST_CBT", 10)]
)
def test_a_dead_units_flagged_effects_still_land(effect, change):
    """Pain's damage, unlike Poison Strike's, lands even if its user died; the
    flag works the same for every after-combat type."""
    plain = countered_to_death(after_combat(effect, "foe", 10))
    flagged = countered_to_death(
        after_combat(effect, "foe", 10, even_if_user_defeated=True)
    )

    assert plain["attacker_final_hp"] == flagged["attacker_final_hp"] == -10
    assert plain["defender_final_hp"] == 50 - 20
    assert flagged["defender_final_hp"] == 50 - 20 + change


# ── if unit attacked ─────────────────────────────────────────────────────────


def test_pain_lands_when_its_user_attacked_then_died():
    result = countered_to_death(pain(10))

    assert result["attacker_final_hp"] == -10
    assert result["defender_final_hp"] == 50 - 20 - 10


def test_pain_does_not_land_when_its_user_died_before_its_turn():
    """The one-shot defender never struck, so unit_attacked fails."""
    assert kill(defender_status=pain(10))["attacker_final_hp"] == 50


def test_an_if_unit_attacked_heal_needs_a_counterattack():
    countering = make_unit("D", atk=25)
    silent = make_unit("D", atk=25, weapon=WeaponType.BOW)
    for defender in (countering, silent):
        defender.active_statuses.append(
            after_combat("HEAL_POST_CBT", "self", 10, conditions=[UNIT_ATTACKED])
        )

    countered = CombatEngine(make_unit("A"), countering).simulate()
    not_countered = CombatEngine(make_unit("A"), silent).simulate()

    assert countered["defender_final_hp"] == 50 - 20 + 10
    assert not_countered["defender_final_hp"] == 50 - 20
