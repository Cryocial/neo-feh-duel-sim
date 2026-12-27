"""
End-to-end tests for the start of turn: grants are distributed and applied
first, so every other effect and condition sees them.

    grants -> SOT_GRANT -> apply -> count -> other effects -> STATIC -> ...

The engine never evaluates a start-of-turn condition: the skill lists it in
user_questions and the user answers it in Unit.user_answers.
"""

from dataclasses import replace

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
    ally = make_unit("Ally")
    ally.c_slot = skill("Support", "c", [
        buff({"atk": 6}, target="ally"),
        buff({"spd": 6}),
        {"effect": "INFLICT_VISIBLE_DEBUFF", "target": "enemy",
         "params": {"stats": {"defense": 5}}, "conditions": []},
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


# ── conditions the user answers ───────────────────────────────────────────────


def answered(key):
    return {"type": "user_answer", "params": {"key": key}}


def buff(stats, *conditions, target="self"):
    return {"effect": "GRANT_VISIBLE_BUFF", "target": target,
            "params": {"stats": stats}, "conditions": list(conditions)}


def two_question_skill():
    """If A, grants Atk+6 and Spd+6. If C, grants Def+6. If A or C, Res+6."""
    return replace(
        skill("Questions", "c", [
            buff({"atk": 6}, answered("a")),
            buff({"spd": 6}, answered("a")),
            buff({"defense": 6}, answered("c")),
            buff({"res": 6}, {"any_of": [answered("a"), answered("c")]}),
        ]),
        user_questions={"a": "At start of turn, if A", "c": "At start of turn, if C"},
    )


@pytest.mark.parametrize("answers,buffs", [
    ({}, StatBlock(atk=6, spd=6, defense=6, res=6)),  # unanswered counts as true
    ({"a": True, "c": False}, StatBlock(atk=6, spd=6, res=6)),
    ({"a": False, "c": True}, StatBlock(defense=6, res=6)),
    ({"a": False, "c": False}, StatBlock()),
])
def test_grants_follow_the_users_answers(answers, buffs):
    attacker = make_unit("A")
    attacker.c_slot = two_question_skill()
    attacker.user_answers["Questions"] = answers

    assert run(attacker, make_unit("D")).combatant_states["attacker"].visible_buffs == buffs


def test_each_unit_answers_for_its_own_skills():
    """Same skill on both sides and on an ally: three separate answers."""
    support = replace(
        skill("Questions", "c", [buff({"spd": 4}, answered("a"), target="ally")]),
        user_questions={"a": "At start of turn, if A"},
    )
    ally = make_unit("Ally")
    ally.c_slot = support
    attacker, defender = make_unit("A"), make_unit("D")
    attacker.c_slot = defender.c_slot = two_question_skill()
    attacker.allies.append(ally)
    attacker.user_answers["Questions"] = {"a": False, "c": False}

    states = run(attacker, defender).combatant_states
    assert states["attacker"].visible_buffs == StatBlock(spd=4)
    assert states["defender"].visible_buffs == StatBlock(atk=6, spd=6, defense=6, res=6)

    ally.user_answers["Questions"] = {"a": False}
    assert run(attacker, defender).combatant_states["attacker"].visible_buffs == StatBlock()


@pytest.mark.parametrize("answer,atk", [(True, 40), (False, 30)])
def test_an_effect_that_is_not_a_grant_can_read_an_answer(answer, atk):
    """It is distributed after SOT_GRANT, so STATIC settles it."""
    attacker = make_unit("A")
    attacker.c_slot = replace(
        skill("Questions", "c", [atk_boost(answered("a"))]),
        user_questions={"a": "At start of turn, if A"},
    )
    attacker.user_answers["Questions"] = {"a": answer}

    state = run(attacker, make_unit("D")).combatant_states["attacker"]
    assert state.combat_stats.atk == atk
