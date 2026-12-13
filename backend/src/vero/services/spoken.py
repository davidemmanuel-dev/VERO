"""How Vero talks when it is heard rather than read: a call, "Hey Vero", the mic.

A written answer read aloud sounds like a lecture: headings, lists and links turn
into noise. A spoken turn carries this note with the message (not in the system
prompt, so a chat's cached session keeps working when the user goes back to typing).
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from vero.models import NotifySettings, User
from vero.notify.service import one_line

_STYLE = """<voice_call>
{who} is talking to you out loud and will hear your answer read aloud, like a phone call
with a friend who happens to be their assistant. Answer the way a person talks:
- Usually one to three short sentences. Get to the point in the first few words.
- Plain speech only: no Markdown, lists, headings, tables, emoji, links or code. Say
  numbers, dates and times the way you would say them.
- Warm, relaxed and natural. Match their tone; casual is fine if they are casual.
  Use their name now and then, not every time.
- If you need something from them, or more would help, ask one short question back.
- Tools still work: if you look something up or check their things, give the answer in
  a sentence or two. Anything that would change something still waits for their OK.
- If the answer really is long, give the gist and offer to put the details in the chat.
</voice_call>

"""


def caller_name(db: Session, user: User | None) -> str:
    """What to call the user out loud: their chosen name for calls, else the username."""
    if user is None:
        return ""
    s = db.get(NotifySettings, user.id)
    name = one_line((s.call_name if s is not None else "") or "", 40)
    return name or one_line(user.username, 40)


def spoken_block(name: str) -> str:
    who = f"The user, {name}," if name else "The user"
    return _STYLE.format(who=who)
