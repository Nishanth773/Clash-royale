from __future__ import annotations

import json

import pytest

from royalevoice.intelligence import AliasError, AliasStore, IntentParser


def test_builtin_aliases_from_spec(aliases):
    assert aliases.resolve("Skarmy") == "Skeleton Army"
    assert aliases.resolve("hog") == "Hog Rider"
    assert aliases.resolve("Mini P") == "Mini P.E.K.K.A"
    assert aliases.resolve("log") == "The Log"


def test_add_alias_is_used_by_parser_immediately(catalog, aliases, parser):
    assert parser.parse("bigboy left bridge").commands[0].card is None
    aliases.add("bigboy", "Mega Knight")
    cmd = parser.parse("bigboy left bridge").commands[0]
    assert (cmd.card, cmd.position) == ("Mega Knight", "left_bridge")


def test_alias_persists_to_disk_and_reloads(catalog, tmp_path):
    path = tmp_path / "a.json"
    AliasStore(catalog, path).add("piggy", "hog")  # card given by alias works too
    assert json.loads(path.read_text()) == {"aliases": {"piggy": "Hog Rider"}}
    assert AliasStore(catalog, path).resolve("piggy") == "Hog Rider"


def test_edit_alias(aliases):
    aliases.add("my boy", "Knight")
    aliases.edit("my boy", "Valkyrie")
    assert aliases.resolve("my boy") == "Valkyrie"


def test_remove_alias(aliases):
    aliases.add("tank", "Giant")
    aliases.remove("tank")
    assert aliases.resolve("tank") is None
    with pytest.raises(AliasError):
        aliases.remove("tank")


def test_cannot_remove_builtin(aliases):
    with pytest.raises(AliasError):
        aliases.remove("skarmy")


def test_unknown_card_rejected(aliases):
    with pytest.raises(AliasError):
        aliases.add("bob", "Super Dragon")


def test_remapping_builtin_needs_overwrite(aliases):
    with pytest.raises(AliasError):
        aliases.add("hog", "Royal Giant")
    aliases.add("hog", "Royal Giant", overwrite=True)
    assert aliases.resolve("hog") == "Royal Giant"


def test_corrupt_user_file_reports_error(catalog, tmp_path):
    p = tmp_path / "a.json"
    p.write_text("{not json")
    with pytest.raises(AliasError):
        AliasStore(catalog, p)


def test_user_file_with_removed_card_is_skipped(catalog, tmp_path):
    p = tmp_path / "a.json"
    p.write_text(json.dumps({"aliases": {"old": "Card That No Longer Exists", "piggy": "Hog Rider"}}))
    s = AliasStore(catalog, p)
    assert s.user_aliases() == {"piggy": "Hog Rider"}


def test_builtin_aliases_have_no_conflicts(catalog):
    # constructing raises AliasError on a conflict
    AliasStore(catalog, None)


def test_every_card_name_parses_to_itself(catalog, aliases):
    p = IntentParser(catalog, aliases)
    for name in catalog.cards:
        cmd = p.parse(f"{name} middle").commands[0]
        assert cmd.card == name, name
