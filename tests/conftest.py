from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")  # render the simulator off-screen in tests
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from royalevoice.config import Settings, load_catalog  # noqa: E402
from royalevoice.intelligence import AliasStore, CommandValidator, IntentParser  # noqa: E402


@pytest.fixture(scope="session")
def catalog():
    return load_catalog()


@pytest.fixture
def aliases(catalog, tmp_path):
    return AliasStore(catalog, tmp_path / "aliases.json")


@pytest.fixture
def parser(catalog, aliases):
    return IntentParser(catalog, aliases)


@pytest.fixture
def validator(catalog):
    return CommandValidator(catalog, Settings().validation)


@pytest.fixture
def interpret(parser, validator):
    """text -> (executable command dicts, {verdict: [issue codes...]} for the rest)"""

    def run(text: str, asr_confidence: float = 1.0):
        report = validator.validate(parser.parse(text, asr_confidence))
        ok = [vc.command.to_dict() for vc in report.executable]
        other = [(vc.verdict.value, sorted({r.code.value for r in vc.reasons})) for vc in report.commands if not vc.executable]
        return ok, other, report

    return run


@pytest.fixture
def tts_dir():
    d = ROOT / "samples" / "tts"
    if not (d / "manifest.json").exists():
        pytest.skip("synthetic samples missing: python scripts/make_tts_samples.py samples/tts")
    return d


# ----------------------------------------------------------------- Phase 2
SIM_SCREENS = ROOT / "tests" / "data" / "sim_screens"


@pytest.fixture
def make_game():
    from royalevoice.simulator import SimulatorConfig, SimulatorGame

    def make(**kw):
        return SimulatorGame(SimulatorConfig(**kw))

    return make


@pytest.fixture
def render():
    """game, (w, h) -> BGR screenshot rendered off-screen (what a capture would see)."""
    from royalevoice.simulator.render import render_frame

    def go(game, size=(540, 960)):
        return render_frame(game, size)[:, :, ::-1].copy()

    return go
