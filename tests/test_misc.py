from __future__ import annotations

import json

import pytest

from royalevoice.app import build_pipeline
from royalevoice.cli import main
from royalevoice.config.settings import CloudFallbackSettings, Settings
from royalevoice.intelligence.cloud_fallback import GeminiTextFallback
from royalevoice.voice.recognizer import build_prompt


# ------------------------------------------------------------ settings
def test_settings_roundtrip(tmp_path):
    s = Settings(user_dir=str(tmp_path))
    s.audio.vad_hangover_ms = 400
    path = s.save()
    assert Settings.load(path).audio.vad_hangover_ms == 400


def test_settings_reject_unknown_keys():
    with pytest.raises(ValueError):
        Settings.from_dict({"audio": {"not_a_setting": 1}})


def test_cloud_fallback_off_by_default():
    assert Settings().cloud_fallback.enabled is False
    assert build_pipeline(Settings(user_dir="/tmp/rv-test")).fallback is None


# ------------------------------------------------------------ gemini fallback
class _FakeResp:
    def __init__(self, text):
        self.text = text


class _FakeModels:
    def __init__(self, payload, calls):
        self.payload, self.calls = payload, calls

    def generate_content(self, model, contents, config):
        self.calls.append(contents)
        return _FakeResp(self.payload)


class _FakeClient:
    def __init__(self, payload, calls):
        self.models = _FakeModels(payload, calls)


def _pipe_with_fallback(tmp_path, payload, monkeypatch, calls):
    monkeypatch.setenv("TEST_GEMINI_KEY", "x")
    s = Settings(user_dir=str(tmp_path))
    s.cloud_fallback = CloudFallbackSettings(enabled=True, api_key_env="TEST_GEMINI_KEY")
    pipe = build_pipeline(s)
    pipe.fallback = GeminiTextFallback(s.cloud_fallback, pipe.aliases, lambda key: _FakeClient(payload, calls))
    return pipe


def test_fallback_not_called_when_offline_parser_succeeds(tmp_path, monkeypatch):
    calls = []
    pipe = _pipe_with_fallback(tmp_path, "{}", monkeypatch, calls)
    pipe.interpret("hog left bridge")
    assert calls == []


def test_fallback_output_still_validated(tmp_path, monkeypatch):
    calls = []
    payload = json.dumps({"commands": [
        {"action": "deploy", "card": "Knight", "position": "enemy_king_tower"},  # invalid placement
        {"action": "deploy", "card": "valk", "position": "center"},
        {"action": "deploy", "card": "Unicorn", "position": "center"},
    ]})
    pipe = _pipe_with_fallback(tmp_path, payload, monkeypatch, calls)
    report = pipe.interpret("could you maybe chuck out the spinning lady somewhere central")
    assert len(calls) == 1 and "spinning lady" in calls[0]
    assert [vc.command.to_dict() for vc in report.executable] == [
        {"action": "deploy", "card": "Valkyrie", "position": "center"}
    ]
    assert len(report.commands) == 3


def test_fallback_garbage_is_ignored(tmp_path, monkeypatch):
    pipe = _pipe_with_fallback(tmp_path, "not json at all", monkeypatch, [])
    report = pipe.interpret("blah blah")
    assert report.commands == []


# ------------------------------------------------------------ recognizer bias + CLI
def test_prompt_contains_terminology(catalog):
    p = build_prompt(catalog.vocabulary())
    for name in ["Valkyrie", "Hog Rider", "Mini P.E.K.K.A", "The Log", "Goblin Barrel"]:
        assert name in p


def test_cli_parse(capsys, tmp_path, monkeypatch):
    monkeypatch.setenv("ROYALEVOICE_HOME", str(tmp_path))
    assert main(["parse", "Drop", "Valkyrie", "in", "the", "middle"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out == {"commands": [{"action": "deploy", "card": "Valkyrie", "position": "center"}]}


def test_cli_alias_add_list_remove(capsys, tmp_path, monkeypatch):
    monkeypatch.setenv("ROYALEVOICE_HOME", str(tmp_path))
    assert main(["alias", "add", "piggy", "Hog Rider"]) == 0
    assert main(["alias", "list"]) == 0
    assert "piggy = Hog Rider" in capsys.readouterr().out
    assert main(["parse", "piggy", "left", "bridge"]) == 0
    assert "Hog Rider" in capsys.readouterr().out
    assert main(["alias", "remove", "piggy"]) == 0
    assert main(["alias", "add", "x", "Not A Card"]) == 2
