"""The validated JSON report is the contract Phase 2+ consumes. Pin it."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from royalevoice.models import SCHEMA_VERSION

jsonschema = pytest.importorskip("jsonschema")
SCHEMA = json.loads((Path(__file__).resolve().parents[1] / "docs" / "command_schema.json").read_text())

PHRASES = [
    "Drop Valkyrie in the middle, then Fireball the right bridge.",
    "skarmy left bridge", "hog at the bridge", "drop banana in the middle", "goblin left bridge",
    "musketeer on their king tower", "pause", "stop", "resume", "cancel the hog", "undo",
    "hog left bridge, cancel that", "no, right bridge", "Valkyrie left bridge, no, right bridge",
    "valkyrie musketeer middle", "um okay", "dragon left bridge",
]


def test_schema_itself_is_valid():
    jsonschema.Draft202012Validator.check_schema(SCHEMA)
    assert SCHEMA["properties"]["schema_version"]["const"] == SCHEMA_VERSION


@pytest.mark.parametrize("text", PHRASES)
def test_report_matches_schema(parser, validator, text):
    for conf in (1.0, 0.3):
        report = validator.validate(parser.parse(text, conf)).to_dict()
        jsonschema.validate(report, SCHEMA)
        json.dumps(report)  # serialisable
