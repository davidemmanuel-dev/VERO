"""Help speech-to-text with the user's own words.

Two things, both the user's own data:
- Hints: the names of people, projects, places and organisations in their knowledge graph,
  and the words they corrected, go to the speech service with each recording (as Whisper's
  `prompt`), so "Adaeze" isn't heard as "a daisy". The service already hears the
  recording; it is told nothing else. Off with the "voice.name_hints" setting.
- Corrections: "heard → meant" pairs the user saved are applied to every transcript.
"""

from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from vero.models import GraphEntity, VoiceWord

MAX_WORDS = 100
MAX_NAMES = 40
HINT_CHARS = 600  # Whisper reads about 220 tokens of prompt
WORD = re.compile(r"^[\w' .&-]{1,60}$")
NAME_KINDS = ("person", "project", "place", "organisation")


class WordError(ValueError):
    pass


def clean(text: str) -> str:
    word = " ".join((text or "").split())
    if not WORD.fullmatch(word):
        raise WordError("Use letters, numbers, spaces and ' . & - (up to 60 characters).")
    return word


def list_words(db: Session, user_id: str) -> list[VoiceWord]:
    return list(
        db.scalars(select(VoiceWord).where(VoiceWord.user_id == user_id).order_by(VoiceWord.heard))
    )


def add_word(db: Session, user_id: str, heard: str, meant: str) -> VoiceWord:
    heard, meant = clean(heard), clean(meant)
    if heard.lower() == meant.lower():
        raise WordError("Those are the same word.")
    words = list_words(db, user_id)
    for w in words:
        if w.heard.lower() == heard.lower():  # a new spelling for the same mishearing
            w.meant = meant
            return w
    if len(words) >= MAX_WORDS:
        raise WordError(f"You can keep up to {MAX_WORDS} words.")
    w = VoiceWord(user_id=user_id, heard=heard, meant=meant)
    db.add(w)
    db.flush()
    return w


def hints(db: Session, user_id: str, *, graph: bool = True) -> str:
    """'Adaeze, Project Apollo, Lekki, …': corrected words first, then recent names."""
    names: list[str] = [w.meant for w in list_words(db, user_id)]
    if graph:
        names += list(
            db.scalars(
                select(GraphEntity.name)
                .where(
                    GraphEntity.user_id == user_id,
                    GraphEntity.status == "active",
                    GraphEntity.flagged.is_(False),
                    GraphEntity.kind.in_(NAME_KINDS),
                )
                .order_by(GraphEntity.updated_at.desc())
                .limit(MAX_NAMES)
            )
        )
    out: list[str] = []
    seen: set[str] = set()
    size = 0
    for name in names:
        flat = " ".join("".join(c if c.isprintable() else " " for c in name).split())
        if not flat or flat.lower() in seen:
            continue
        if size + len(flat) + 2 > HINT_CHARS:
            break
        seen.add(flat.lower())
        out.append(flat)
        size += len(flat) + 2
    return ", ".join(out)


def fix(text: str, words: list[VoiceWord]) -> str:
    """Applies the user's corrections (whole words, any case), longest first."""
    for w in sorted(words, key=lambda w: -len(w.heard)):
        pattern = re.compile(rf"(?<!\w){re.escape(w.heard)}(?!\w)", re.IGNORECASE)
        meant = w.meant
        text = pattern.sub(lambda _m: meant, text)  # noqa: B023 (used at once)
    return text
