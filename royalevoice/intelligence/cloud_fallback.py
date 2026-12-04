"""OPTIONAL text-only Gemini fallback. Off by default.

Only used when the offline parser understood nothing, and only if the user
turned it on and set an API key. It receives the transcript TEXT only:
never audio, never screenshots. Its output is turned back into normal
Command objects and goes through the same validator as everything else,
so it can never produce an action the offline rules would reject.

The real-time path does not depend on it: if it is slow, disabled,
unreachable or returns garbage, the result is simply "no command".
"""

from __future__ import annotations

import json
import os
from typing import Any, Callable, Optional

from ..config.settings import CloudFallbackSettings
from ..models import Action, Command, ParseResult
from .aliases import AliasStore

_PROMPT = """You convert Clash Royale voice commands into JSON. Reply with JSON only:
{{"commands": [{{"action": "deploy"|"pause"|"stop"|"resume"|"cancel", "card": <card or null>, "position": <position or null>}}]}}
Allowed cards: {cards}
Allowed positions: {positions}
If you are not sure, return {{"commands": []}}.
Command: "{text}"
"""


class GeminiTextFallback:
    def __init__(
        self,
        settings: CloudFallbackSettings,
        aliases: AliasStore,
        client_factory: Optional[Callable[[str], Any]] = None,
    ) -> None:
        self.settings = settings
        self.aliases = aliases
        self._client_factory = client_factory
        self._client = None

    @property
    def available(self) -> bool:
        return bool(self.settings.enabled and os.environ.get(self.settings.api_key_env))

    def _get_client(self):
        if self._client is None:
            key = os.environ[self.settings.api_key_env]
            if self._client_factory:
                self._client = self._client_factory(key)
            else:  # pragma: no cover - needs network + key
                from google import genai  # pip install google-genai

                self._client = genai.Client(api_key=key)
        return self._client

    def parse(self, text: str, asr_confidence: float = 1.0) -> Optional[ParseResult]:
        """Returns None when disabled/unavailable/failed. Never raises."""
        if not self.available or not text.strip():
            return None
        cat = self.aliases.catalog
        prompt = _PROMPT.format(
            cards=", ".join(cat.cards), positions=", ".join(cat.positions), text=text.replace('"', "'")
        )
        try:
            client = self._get_client()
            resp = client.models.generate_content(
                model=self.settings.model,
                contents=prompt,
                config={"response_mime_type": "application/json", "temperature": 0,
                        "http_options": {"timeout": int(self.settings.timeout_s * 1000)}},
            )
            data = json.loads(getattr(resp, "text", "") or "{}")
        except Exception:
            return None
        result = ParseResult(text=text, normalized=text.lower())
        for raw in data.get("commands", []) if isinstance(data, dict) else []:
            try:
                action = Action(raw.get("action"))
            except ValueError:
                continue
            if action is Action.CORRECT:
                continue
            card = raw.get("card")
            pos = raw.get("position")
            card = self.aliases.canonical_card(card) if isinstance(card, str) else None
            pos = pos if isinstance(pos, str) and pos in cat.positions else None
            cmd = Command(action, card=card, position=pos, source_text=f"[gemini] {text}", asr_confidence=asr_confidence)
            if action in (Action.CANCEL, Action.STOP):
                cmd.scope = card or "all"
            result.commands.append(cmd)
        return result
