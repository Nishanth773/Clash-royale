"""Command parsing tests (Module F). Each case: spoken text -> executable
commands, plus the codes of anything that was refused or needs clarifying."""

from __future__ import annotations

import pytest

D = "deploy"


def dep(card, pos):
    return {"action": D, "card": card, "position": pos}


# ---------------------------------------------------------------- happy paths
SINGLE = [
    ("Drop Valkyrie in the middle", [dep("Valkyrie", "center")]),
    ("Hog Rider left bridge", [dep("Hog Rider", "left_bridge")]),
    ("Fireball the right bridge", [dep("Fireball", "right_bridge")]),
    ("Skeleton Army in the center", [dep("Skeleton Army", "center")]),
    ("Musketeer behind the king tower", [dep("Musketeer", "back_center")]),
    ("Mini P.E.K.K.A. at the left bridge", [dep("Mini P.E.K.K.A", "left_bridge")]),
    ("The Log on the left lane", [dep("The Log", "left_bridge")]),
    ("Play knight in the middle", [dep("Knight", "center")]),
    ("Wizard at my left tower", [dep("Wizard", "left_tower")]),
    ("Arrows on their right tower", [dep("Arrows", "enemy_right_tower")]),
    ("Goblin Barrel on the enemy left tower", [dep("Goblin Barrel", "enemy_left_tower")]),
    ("put the log on the left bridge right now", [dep("The Log", "left_bridge")]),
    ("hog rider to the right bridge please", [dep("Hog Rider", "right_bridge")]),
    ("Fireball the king tower", [dep("Fireball", "enemy_king_tower")]),
    ("PEKKA back left", [dep("P.E.K.K.A", "back_left")]),
    ("left bridge hog", [dep("Hog Rider", "left_bridge")]),  # position first
    ("Mega Knight in the middle", [dep("Mega Knight", "center")]),  # longest match beats "knight"
    ("ice golem right bridge", [dep("Ice Golem", "right_bridge")]),  # beats "golem"
]

ALIASES = [
    ("skarmy left bridge", [dep("Skeleton Army", "left_bridge")]),
    ("hog right", [dep("Hog Rider", "right_bridge")]),
    ("mini p in the middle", [dep("Mini P.E.K.K.A", "center")]),
    ("log the right bridge", [dep("The Log", "right_bridge")]),
    ("valk centre", [dep("Valkyrie", "center")]),
    ("musky behind the king", [dep("Musketeer", "back_center")]),
    ("e wiz left tower", [dep("Electro Wizard", "left_tower")]),
    ("x-bow in the middle", [dep("X-Bow", "center")]),
]

PRONUNCIATION = [
    ("valkerie middle", [dep("Valkyrie", "center")]),
    ("hog writer right bridge", [dep("Hog Rider", "right_bridge")]),
    ("mini pecker left bridge", [dep("Mini P.E.K.K.A", "left_bridge")]),
    ("fire ball the left bridge", [dep("Fireball", "left_bridge")]),
    ("scarmy in the middle", [dep("Skeleton Army", "center")]),
    ("musket ear in the middle", [dep("Musketeer", "center")]),
    ("play the night at the back", [dep("Knight", "back_center")]),
    ("goblin barel on their left tower", [dep("Goblin Barrel", "enemy_left_tower")]),  # fuzzy
    ("valkyree write bridge", [dep("Valkyrie", "right_bridge")]),  # write -> right
    ("Wizzard left bridge", [dep("Wizard", "left_bridge")]),
]

MULTI = [
    ("Drop Valkyrie in the middle, then Fireball the right bridge.",
     [dep("Valkyrie", "center"), dep("Fireball", "right_bridge")]),
    ("hog left then log right", [dep("Hog Rider", "left_bridge"), dep("The Log", "right_bridge")]),
    ("knight and musketeer in the middle", [dep("Knight", "center"), dep("Musketeer", "center")]),
    ("giant back right, after that wizard behind it in the middle",
     [dep("Giant", "back_right"), dep("Wizard", "center")]),
    ("arrows their left tower and then goblin barrel their left tower",
     [dep("Arrows", "enemy_left_tower"), dep("Goblin Barrel", "enemy_left_tower")]),
    ("hog left bridge. zap left bridge. ice spirit left bridge",
     [dep("Hog Rider", "left_bridge"), dep("Zap", "left_bridge"), dep("Ice Spirit", "left_bridge")]),
    ("Hog, left bridge", [dep("Hog Rider", "left_bridge")]),
]

CORRECTIONS = [
    ("Valkyrie left bridge, no, right bridge", [dep("Valkyrie", "right_bridge")]),
    ("Valkyrie left bridge no wait right bridge", [dep("Valkyrie", "right_bridge")]),
    ("Drop wizard, actually musketeer, in the middle", [dep("Musketeer", "center")]),
    ("fireball left bridge sorry I mean the right bridge", [dep("Fireball", "right_bridge")]),
    ("knight in the middle, make that valkyrie", [dep("Valkyrie", "center")]),
    ("hog left bridge, put it right bridge instead", [dep("Hog Rider", "right_bridge")]),
]


@pytest.mark.parametrize("text,expected", SINGLE + ALIASES + PRONUNCIATION + MULTI + CORRECTIONS)
def test_executable_commands(interpret, text, expected):
    ok, other, _ = interpret(text)
    assert ok == expected
    assert other == []


def test_spec_example_exact_output(parser):
    r = parser.parse("Drop Valkyrie in the middle, then Fireball the right bridge.")
    assert r.to_dict() == {
        "commands": [
            {"action": "deploy", "card": "Valkyrie", "position": "center"},
            {"action": "deploy", "card": "Fireball", "position": "right_bridge"},
        ]
    }


def test_corrected_flag_is_set(parser):
    cmd = parser.parse("Valkyrie left bridge, no, right bridge").commands[0]
    assert cmd.corrected and cmd.position == "right_bridge"


def test_cross_utterance_correction_emits_correct_action(interpret):
    ok, other, _ = interpret("no, right bridge")
    assert ok == [{"action": "correct", "position": "right_bridge"}]


# ---------------------------------------------------------------- controls
CONTROLS = [
    ("pause", [{"action": "pause"}]),
    ("hold on", [{"action": "pause"}]),
    ("wait a second", [{"action": "pause"}]),
    ("wait", [{"action": "pause"}]),
    ("stop", [{"action": "stop", "scope": "all"}]),
    ("stop everything", [{"action": "stop", "scope": "all"}]),
    ("emergency stop", [{"action": "stop", "scope": "all"}]),
    ("resume", [{"action": "resume"}]),
    ("unpause", [{"action": "resume"}]),
    ("carry on", [{"action": "resume"}]),
    ("cancel", [{"action": "cancel", "scope": "all"}]),
    ("cancel everything", [{"action": "cancel", "scope": "all"}]),
    ("clear the queue", [{"action": "cancel", "scope": "all"}]),
    ("cancel last", [{"action": "cancel", "scope": "last"}]),
    ("undo", [{"action": "cancel", "scope": "last"}]),
    ("never mind", [{"action": "cancel", "scope": "all"}]),
    ("cancel the hog", [{"action": "cancel", "card": "Hog Rider", "scope": "Hog Rider"}]),
    ("stop the skarmy", [{"action": "cancel", "card": "Skeleton Army", "scope": "Skeleton Army"}]),
]


@pytest.mark.parametrize("text,expected", CONTROLS)
def test_control_commands(interpret, text, expected):
    ok, other, _ = interpret(text)
    assert ok == expected
    assert other == []


def test_cancel_inside_utterance_removes_previous_command(interpret):
    ok, other, _ = interpret("hog left bridge, cancel that")
    assert ok == []
    assert ("rejected", ["cancelled_in_utterance"]) in other


def test_cancel_all_then_new_command(interpret):
    ok, other, _ = interpret("hog left bridge and cancel everything then knight middle")
    assert ok == [{"action": "cancel", "scope": "all"}, dep("Knight", "center")]
    assert other == [("rejected", ["cancelled_in_utterance"])]


def test_controls_dispatch_before_deploys(parser, validator):
    report = validator.validate(parser.parse("hog left bridge then pause"))
    order = [vc.command.action.value for vc in validator.ordered(report)]
    assert order == ["pause", "deploy"]


def test_pause_with_low_confidence_still_stops(interpret):
    ok, _, _ = interpret("pause", asr_confidence=0.45)
    assert ok == [{"action": "pause"}]


def test_resume_with_low_confidence_is_not_executed(interpret):
    ok, other, _ = interpret("resume", asr_confidence=0.45)
    assert ok == []
    assert other == [("needs_clarification", ["low_asr_confidence"])]


# ---------------------------------------------------------------- refusals
REFUSED = [
    ("drop banana in the middle", [("rejected", ["unknown_card"])]),
    ("play the dinosaur on the left bridge", [("rejected", ["unknown_card"])]),
    ("hog at the bridge", [("needs_clarification", ["ambiguous_position"])]),
    ("goblin left bridge", [("needs_clarification", ["ambiguous_card"])]),
    ("drop spirit in the middle", [("needs_clarification", ["ambiguous_card"])]),
    ("valkyrie", [("needs_clarification", ["missing_position"])]),
    ("play something left bridge", [("rejected", ["unknown_card"])]),
    ("put it on the right bridge", [("needs_clarification", ["missing_card"])]),
    ("musketeer on their king tower", [("rejected", ["invalid_placement"])]),
    ("hog rider on the enemy left tower", [("rejected", ["invalid_placement"])]),
    ("dragon left bridge", [("needs_clarification", ["low_match_confidence"])]),  # partial match only
    ("hog left bridge right bridge", [("needs_clarification", ["ambiguous_position"])]),
    ("valkyrie musketeer middle", [("needs_clarification", ["missing_position", "multiple_cards"])]),
]


@pytest.mark.parametrize("text,expected_other", REFUSED)
def test_refused_or_unclear_commands_are_never_executable(interpret, text, expected_other):
    ok, other, _ = interpret(text)
    # "valkyrie musketeer middle": musketeer has a position, valkyrie doesn't
    if text == "valkyrie musketeer middle":
        assert ok == [dep("Musketeer", "center")]
    else:
        assert ok == []
    assert other == expected_other


@pytest.mark.parametrize("text", ["um okay", "", "uh", "no", "the the the", "what a game"])
def test_noise_and_filler_produce_no_command(interpret, text):
    ok, other, report = interpret(text)
    assert ok == [] and other == []
    assert [i.code.value for i in report.parse.issues] == ["no_command"]


@pytest.mark.parametrize("conf", [0.0, 0.3, 0.5])
def test_low_asr_confidence_blocks_deploy(interpret, conf):
    ok, other, _ = interpret("hog rider left bridge", asr_confidence=conf)
    assert ok == []
    assert other == [("needs_clarification", ["low_asr_confidence"])]


def test_fuzzy_match_reports_score(parser):
    cmd = parser.parse("goblin barel left bridge").commands[0]
    assert cmd.card == "Goblin Barrel"
    assert 0.86 <= cmd.card_score < 1.0


def test_parser_is_fast(parser):
    import time

    t0 = time.perf_counter()
    for _ in range(200):
        parser.parse("Drop Valkyrie in the middle, then Fireball the right bridge, no wait, the left bridge")
    per_call_ms = (time.perf_counter() - t0) * 1000 / 200
    assert per_call_ms < 5.0


def test_stop_halts_and_drops_commands_in_same_phrase(interpret, parser, validator):
    ok, other, report = interpret("hog left bridge, stop")
    assert ok == [{"action": "stop", "scope": "all"}]
    assert other == [("rejected", ["cancelled_in_utterance"])]
    assert validator.ordered(report)[0].priority == 110  # stop outranks everything


def test_stop_with_low_confidence_still_executes(interpret):
    ok, _, _ = interpret("stop", asr_confidence=0.45)
    assert ok == [{"action": "stop", "scope": "all"}]
