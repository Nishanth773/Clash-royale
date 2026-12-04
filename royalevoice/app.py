"""Wires the Phase 1 components together from Settings."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from .config import Catalog, Settings, load_catalog
from .intelligence import AliasStore, CommandValidator, IntentParser
from .intelligence.cloud_fallback import GeminiTextFallback
from .models import ValidationReport


@dataclass
class CommandPipeline:
    """Text -> validated commands. Fully offline unless the user enabled the fallback."""

    catalog: Catalog
    aliases: AliasStore
    parser: IntentParser
    validator: CommandValidator
    fallback: Optional[GeminiTextFallback] = None

    def interpret(self, text: str, asr_confidence: float = 1.0) -> ValidationReport:
        parse = self.parser.parse(text, asr_confidence)
        if not parse.commands and self.fallback is not None and self.fallback.available:
            alt = self.fallback.parse(text, asr_confidence)
            if alt is not None and alt.commands:
                alt.issues = parse.issues
                parse = alt
        return self.validator.validate(parse)


def build_pipeline(settings: Optional[Settings] = None) -> CommandPipeline:
    settings = settings or Settings()
    catalog = load_catalog()
    aliases = AliasStore(catalog, settings.user_aliases_path)
    parser = IntentParser(catalog, aliases)
    validator = CommandValidator(catalog, settings.validation)
    fallback = GeminiTextFallback(settings.cloud_fallback, aliases) if settings.cloud_fallback.enabled else None
    return CommandPipeline(catalog, aliases, parser, validator, fallback)


def vosk_phrases(pipeline: CommandPipeline) -> list[str]:
    """Every word the parser understands, for Vosk's restricted grammar."""
    from .intelligence.vocabulary import (
        CANCEL_PHRASES, CORRECTION_PREFIXES, DEPLOY_VERBS, PAUSE_PHRASES, RESUME_PHRASES, SEPARATORS, STOPWORDS,
    )

    phrases = [e.phrase for e in pipeline.aliases.entries()]
    for p in pipeline.catalog.positions.values():
        phrases.extend(p.synonyms)
    phrases.extend(pipeline.catalog.ambiguous_positions)
    phrases.extend(PAUSE_PHRASES + RESUME_PHRASES + CANCEL_PHRASES + CORRECTION_PREFIXES)
    phrases.extend(s for s, _ in SEPARATORS)
    phrases.extend(DEPLOY_VERBS)
    phrases.extend(STOPWORDS)
    return phrases
