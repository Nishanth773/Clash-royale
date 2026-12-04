"""Fixed command vocabulary: verbs, control phrases, fillers."""

from __future__ import annotations

DEPLOY_VERBS = frozenset(
    "drop play place put deploy send cast throw use spawn launch toss push "
    "summon release plant go".split()
)

# Phrases (normalised) mapped to control intents. Longest phrase wins.
PAUSE_PHRASES = (
    "pause", "pause it", "pause everything", "pause the queue", "pause queue",
    "hold on", "hold up", "hold it", "hold everything", "wait a second", "wait a sec", "one sec", "one second",
)
# Emergency stop: halts AND drops everything queued.
STOP_PHRASES = (
    "stop", "stop it", "stop everything", "stop playing", "stop all", "emergency stop", "full stop",
    "stop stop", "halt",
)
RESUME_PHRASES = (
    "resume", "continue", "unpause", "carry on", "go on", "keep going", "start again",
    "resume the queue", "resume queue", "lets go again", "back on",
)
CANCEL_PHRASES = (
    "cancel", "abort", "nevermind", "forget it", "forget that", "scratch that",
    "clear queue", "clear the queue", "clear all", "clear everything", "undo",
    "dont do that", "dont", "delete that", "remove that", "cancel it",
)
# words that set cancel scope
CANCEL_SCOPE_LAST = frozenset({"last", "that", "previous", "undo", "scratch", "it", "one"})
CANCEL_SCOPE_ALL = frozenset({"all", "everything", "queue", "clear"})

# Correction markers. Checked at clause start (after splitting).
CORRECTION_PREFIXES = (
    "no wait", "no no", "no sorry", "oh no", "no", "nope", "actually", "i mean", "sorry",
    "wait", "correction", "make that", "make it", "change that to", "change it to",
    "rather", "or rather", "i meant",
)
CORRECTION_SUFFIXES = ("instead",)

# Split points inside an utterance. Longest first. Value = connector type.
SEPARATORS = (
    ("and then", "then"), ("after that", "then"), ("afterwards", "then"),
    ("followed by", "then"), ("then", "then"), ("next", "then"), ("and", "and"),
)
# Split before these correction markers even without punctuation.
INLINE_CORRECTION_MARKERS = (
    "no wait", "no sorry", "no no", "actually", "i mean", "i meant", "sorry", "no", "nope",
    "or rather", "make that",
)

STOPWORDS = frozenset(
    """a an the at on in to into onto of my me please now quick quickly fast it that this
    there them him her over up down just gonna want wanna i you can could let lets some with for
    um uh uhh umm like okay ok yeah yes so go do the hey bro ah oh er erm well
    put place by near behind front side lane his their our its your one two be is are was
    get got need needs should would will here card""".split()
)

# Generic words that appear inside card names but are never a card on their own.
GENERIC_CARD_WORDS = frozenset({"the", "royal", "mega", "baby", "spear", "electro", "x", "e", "mini"})

# Every word used by control and correction phrases: never fuzzy-matched to a card
# ("undo" must not become "Tornado").
CONTROL_WORDS = frozenset(
    w
    for group in (PAUSE_PHRASES, STOP_PHRASES, RESUME_PHRASES, CANCEL_PHRASES, CORRECTION_PREFIXES, CORRECTION_SUFFIXES)
    for p in group
    for w in p.split()
) | frozenset({"cancel", "last", "everything", "all", "previous", "then", "and", "after", "next"})
