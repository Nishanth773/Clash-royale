from __future__ import annotations

from royalevoice.config.settings import ValidationSettings
from royalevoice.intelligence import CommandValidator
from royalevoice.models import Action, Command, IssueCode, ParseResult, Verdict


def _validate(catalog, *cmds, settings=None):
    v = CommandValidator(catalog, settings or ValidationSettings())
    return v.validate(ParseResult("t", "t", list(cmds)))


def test_valid_deploy_is_executable(catalog):
    r = _validate(catalog, Command(Action.DEPLOY, "Hog Rider", "left_bridge"))
    assert r.commands[0].verdict is Verdict.EXECUTABLE


def test_unknown_card_name_rejected_even_if_parser_let_it_through(catalog):
    r = _validate(catalog, Command(Action.DEPLOY, "Hogg Ryder", "left_bridge"))
    assert r.commands[0].verdict is Verdict.REJECTED
    assert r.commands[0].reasons[0].code is IssueCode.UNKNOWN_CARD


def test_unknown_position_rejected(catalog):
    r = _validate(catalog, Command(Action.DEPLOY, "Knight", "river_middle"))
    assert r.commands[0].verdict is Verdict.REJECTED


def test_spell_may_target_enemy_side_troop_may_not(catalog):
    r = _validate(
        catalog,
        Command(Action.DEPLOY, "Fireball", "enemy_left_tower"),
        Command(Action.DEPLOY, "Miner", "enemy_left_tower"),
        Command(Action.DEPLOY, "Knight", "enemy_left_tower"),
        Command(Action.DEPLOY, "Cannon", "enemy_king_tower"),
    )
    assert [c.verdict for c in r.commands] == [Verdict.EXECUTABLE, Verdict.EXECUTABLE, Verdict.REJECTED, Verdict.REJECTED]


def test_thresholds_are_configurable(catalog):
    strict = ValidationSettings(min_asr_confidence=0.95)
    r = _validate(catalog, Command(Action.DEPLOY, "Knight", "center", asr_confidence=0.9), settings=strict)
    assert r.commands[0].verdict is Verdict.NEEDS_CLARIFICATION


def test_low_card_match_score_needs_clarification(catalog):
    r = _validate(catalog, Command(Action.DEPLOY, "Knight", "center", card_score=0.8))
    assert r.commands[0].verdict is Verdict.NEEDS_CLARIFICATION
    assert r.commands[0].reasons[0].code is IssueCode.LOW_MATCH_CONFIDENCE


def test_missing_fields_need_clarification(catalog):
    r = _validate(catalog, Command(Action.DEPLOY, None, "center"), Command(Action.DEPLOY, "Knight", None))
    assert [c.verdict for c in r.commands] == [Verdict.NEEDS_CLARIFICATION] * 2


def test_priority_order(catalog):
    v = CommandValidator(catalog)
    r = v.validate(ParseResult("t", "t", [
        Command(Action.DEPLOY, "Knight", "center"),
        Command(Action.RESUME),
        Command(Action.CANCEL, scope="all"),
        Command(Action.PAUSE),
    ]))
    assert [c.command.action for c in v.ordered(r)] == [Action.CANCEL, Action.PAUSE, Action.RESUME, Action.DEPLOY]


def test_correction_with_invalid_placement_is_rejected(catalog):
    r = _validate(catalog, Command(Action.CORRECT, "Knight", "enemy_king_tower"))
    assert r.commands[0].verdict is Verdict.REJECTED


def test_check_placement_helper(catalog):
    v = CommandValidator(catalog)
    assert v.check_placement("Valkyrie", "center") == []
    assert v.check_placement("Valkyrie", "enemy_king_tower")[0].code is IssueCode.INVALID_PLACEMENT


def test_report_serialises(catalog):
    d = _validate(catalog, Command(Action.DEPLOY, "Knight", "center")).to_dict()
    assert d["commands"][0]["verdict"] == "executable"
