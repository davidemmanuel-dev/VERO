"""skill_use: read the instructions of one of the user's skills. skill_propose: suggest
a new one, which the user reviews before it is saved."""

from __future__ import annotations

from pydantic import Field

from vero.agent.tools.base import ToolArgs, ToolContext, ToolError, ToolSpec
from vero.services.skills import (
    DESCRIPTION_MAX,
    INSTRUCTIONS_MAX,
    NAME_PATTERN,
    SkillError,
    find_skill,
    suggest,
)


class SkillUseArgs(ToolArgs):
    name: str = Field(pattern=NAME_PATTERN, description="The skill's name, as listed.")


async def _use(ctx: ToolContext, args: SkillUseArgs) -> str:
    with ctx.db.session() as db:
        skill = find_skill(db, ctx.user_id, ctx.settings, args.name)
    if skill is None:
        raise ToolError(f"There is no skill called {args.name}.")
    return f"Instructions of the skill '{skill.name}':\n\n{skill.instructions}"


SKILL_USE = ToolSpec(
    name="skill_use",
    description=(
        "Read the full instructions of one of the user's saved skills (listed in the "
        "system prompt under Skills). Use it when the request matches a skill."
    ),
    args=SkillUseArgs,
    risk="safe",
    handler=_use,
    # Written by the user or the server operator, never by a model or a web page.
    untrusted_output=False,
)


class SkillProposeArgs(ToolArgs):
    name: str = Field(
        pattern=NAME_PATTERN, description="Lower-case words joined by dashes, e.g. weekly-report"
    )
    description: str = Field(
        min_length=1, max_length=DESCRIPTION_MAX, description="One sentence: when to use it"
    )
    instructions: str = Field(
        min_length=1, max_length=INSTRUCTIONS_MAX, description="The steps and output format"
    )


async def _propose(ctx: ToolContext, args: SkillProposeArgs) -> str:
    if ctx.extra.get("tainted"):
        # Outside content was read in this reply: it could try to plant instructions
        # that would run in every later chat.
        raise ToolError(
            "Not suggested: a skill can't be written in a reply that read a web page, "
            "document or other outside content. Ask the user to type /learn in a new "
            "message, or to write the skill themselves in the Skills panel."
        )
    if ctx.extra.get("skill_proposed"):
        raise ToolError("One skill suggestion per reply; let the user review it.")
    with ctx.db.session() as db:
        try:
            skill = suggest(
                db,
                ctx.user_id,
                args.name,
                args.description,
                args.instructions,
                conversation_id=ctx.conversation_id,
            )
        except SkillError as exc:
            raise ToolError(str(exc)) from None
        db.commit()
    ctx.extra["skill_proposed"] = skill.id
    return (
        f"Suggested the skill '{args.name}'. It is not saved yet: the user will see it in "
        "the Skills panel, can edit it, and decides whether to save it. Tell them briefly."
    )


SKILL_PROPOSE = ToolSpec(
    name="skill_propose",
    description=(
        "Suggest saving a reusable skill (instructions for a task the user repeats). Use it "
        "when the user types /learn or agrees to save one; after a multi-step task they are "
        "likely to repeat, you may offer it first. The user reviews it before it is saved."
    ),
    args=SkillProposeArgs,
    # Only creates a switched-off suggestion; nothing is used until the user saves it.
    risk="safe",
    handler=_propose,
    untrusted_output=False,
)
