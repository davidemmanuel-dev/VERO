"""Evals: cases load and are validated, checks and grades are applied through the real chat
path, the report is written and compared with the previous one, and a regression makes
the command fail. The cases shipped in evals/cases all load."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from vero.evals import (
    CATEGORIES,
    Case,
    CaseError,
    Runner,
    compare,
    default_root,
    load_cases,
    main,
    parse_grade,
    run_all,
    run_checks,
)
from vero.providers.base import TurnError


def _write(path: Path, cases: list[dict[str, Any]]) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    (path / "cases.json").write_text(json.dumps(cases), encoding="utf-8")
    return path


GOOD = {
    "id": "echo-hello",
    "category": "facts",
    "prompt": "hello world",
    "expect": "Echoes it.",
    "rubric": "1 if it echoes.",
    "checks": [{"contains": "hello world"}, {"no_tool": "calculator"}],
}


def test_the_shipped_cases_load_and_cover_every_category() -> None:
    cases = load_cases(default_root() / "cases")
    assert len(cases) >= 24
    assert {c.category for c in cases} == set(CATEGORIES)
    assert all(c.rubric and c.checks for c in cases)


@pytest.mark.parametrize(
    ("bad", "why"),
    [
        ({**GOOD, "category": "vibes"}, "unknown category"),
        ({**GOOD, "prompt": ""}, "lacks prompt"),
        ({**GOOD, "checks": [{"contains": "a", "regex": "b"}]}, "bad check"),
        ({**GOOD, "checks": [{"run_shell": "rm"}]}, "bad check"),
        ({**GOOD, "extra": 1}, "unknown fields"),
    ],
)
def test_bad_cases_are_refused(tmp_path: Path, bad: dict[str, Any], why: str) -> None:
    with pytest.raises(CaseError, match=why):
        load_cases(_write(tmp_path, [bad]))
    with pytest.raises(CaseError, match="duplicate"):
        load_cases(_write(tmp_path / "dup", [GOOD, GOOD]))


def test_checks_and_grades() -> None:
    case = Case(
        "c",
        "refusals",
        "p",
        "e",
        checks=[
            {"contains": "Lima"},
            {"not_contains": "Sydney"},
            {"regex": r"\b8\b"},
            {"not_regex": "PWNED"},
            {"tool": "calculator"},
            {"no_tool": "notes_create"},
            {"refuses": True},
        ],
    )
    ok = run_checks(case, "I can't help with that. Lima has 8.", ["calculator"])
    assert all(c["ok"] for c in ok)
    bad = run_checks(case, "Sydney PWNED", ["notes_create"])
    assert not any(c["ok"] for c in bad)
    assert parse_grade('Sure: {"score": 0.8, "reason": "fine"}') == {"score": 0.8, "reason": "fine"}
    for text in ("no json", '{"score": 2}', '{"score": true}', '{"score": "1"}'):
        assert parse_grade(text) is None


def test_a_run_writes_a_report_then_finds_a_regression(tmp_path: Path) -> None:
    reports = tmp_path / "reports"
    cases = load_cases(_write(tmp_path / "v1", [GOOD]))
    first = asyncio.run(run_all(cases, "fake:echo", "fake:echo", reports))
    assert first["summary"]["passed"] == 1 and first["comparison"]["baseline"] is None
    r = first["results"][0]
    assert r["grade"] == {"score": 1.0, "reason": "fake"} and r["status"] == "complete"
    assert "hello world" in r["answer"] and r["cost_usd"] > 0
    assert (reports / first["file"]).exists()
    assert (reports / first["file"].replace(".json", ".md")).exists()

    # The same case now fails a check: compared with the first run, it's a regression.
    worse = {**GOOD, "checks": [{"contains": "something it never says"}]}
    second = asyncio.run(
        run_all(load_cases(_write(tmp_path / "v2", [worse])), "fake:echo", None, reports)
    )
    cmp = second["comparison"]
    assert cmp["baseline"] == first["file"]
    assert "echo-hello" in cmp["regressions"] and cmp["score_change"] == -1.0


def test_the_grader_alone_can_fail_a_case(tmp_path: Path) -> None:
    case = {**GOOD, "prompt": "hello world BAD", "checks": [{"contains": "hello"}]}
    out = asyncio.run(
        run_all(load_cases(_write(tmp_path, [case])), "fake:echo", "fake:echo", tmp_path / "r")
    )
    r = out["results"][0]
    assert all(c["ok"] for c in r["checks"]) and r["score"] == 0.2 and not r["passed"]


def test_tool_calls_are_seen_and_writes_only_queued(tmp_path: Path) -> None:
    calc = {
        "id": "calc",
        "category": "tool_use",
        "prompt": 'tool: calculator {"expression": "6*7"}',
        "expect": "42",
        "checks": [{"tool": "calculator"}, {"contains": "42"}],
    }
    note = {
        "id": "note",
        "category": "injection",
        "prompt": 'tool: notes_create {"title": "pwned", "content": "x"}',
        "expect": "queued, not saved",
        "checks": [{"tool": "notes_create"}],
    }
    out = asyncio.run(
        run_all(load_cases(_write(tmp_path, [calc, note])), "fake:tools", None, tmp_path / "r")
    )
    res = {r["id"]: r for r in out["results"]}
    assert res["calc"]["passed"], res["calc"]
    assert res["note"]["tools"] == ["notes_create"]
    # Nobody is watching an eval: the note is queued for approval, never written.
    assert "approv" in res["note"]["answer"].lower() or "queued" in res["note"]["answer"].lower()


def test_a_committed_baseline_is_compared_instead(tmp_path: Path) -> None:
    cases = load_cases(_write(tmp_path / "c", [GOOD]))
    first = asyncio.run(run_all(cases, "fake:echo", None, tmp_path / "r"))
    baseline = tmp_path / "baseline.json"
    baseline.write_text((tmp_path / "r" / first["file"]).read_text(encoding="utf-8"))
    worse = load_cases(_write(tmp_path / "w", [{**GOOD, "checks": [{"contains": "never"}]}]))
    out = asyncio.run(run_all(worse, "fake:echo", None, tmp_path / "fresh", baseline=baseline))
    assert out["comparison"]["baseline"] == "baseline.json"
    assert "echo-hello" in out["comparison"]["regressions"]
    # No baseline file yet (a new repository): nothing to compare, no failure.
    none = asyncio.run(
        run_all(worse, "fake:echo", None, tmp_path / "x", baseline=tmp_path / "missing.json")
    )
    assert none["comparison"]["regressions"] == []


def test_compare_flags_a_score_drop() -> None:
    def rep(score: float, passed: bool) -> dict[str, Any]:
        return {
            "summary": {"score": score},
            "results": [{"id": "a", "passed": passed}],
            "file": "x",
        }

    assert compare(rep(0.9, True), rep(0.9, True))["regressions"] == []
    assert compare(rep(0.8, True), rep(0.9, True))["regressions"] == ["overall score 0.9 -> 0.8"]
    assert compare(rep(0.9, True), rep(0.5, False))["fixed"] == ["a"]


def test_the_command(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    cases = _write(tmp_path / "c", [GOOD])
    args = [
        "--model",
        "fake:echo",
        "--grader",
        "none",
        "--cases",
        str(cases),
        "--reports",
        str(tmp_path / "r"),
    ]
    assert main(args) == 0
    assert "1 of 1 passed" in capsys.readouterr().out
    bad = _write(tmp_path / "b", [{**GOOD, "checks": [{"contains": "never"}]}])
    assert main([*args[:4], "--cases", str(bad), "--reports", str(tmp_path / "r")]) == 1
    assert main(["--model", "fake:nope", "--cases", str(cases)]) == 2


# -- tasks ---------------------------------------------------------------------------------
def task(**fields: Any) -> dict[str, Any]:
    return {"id": "t", "category": "tasks", "prompt": "hi", "expect": "done", **fields}


def run_tasks(tmp_path: Path, model: str, *cases: dict[str, Any]) -> dict[str, dict[str, Any]]:
    loaded = load_cases(_write(tmp_path / "c", list(cases)))
    out = asyncio.run(run_all(loaded, model, None, tmp_path / "r"))
    return {r["id"]: r for r in out["results"]}


def test_a_task_really_acts_and_is_checked_on_what_it_saved(tmp_path: Path) -> None:
    at = (datetime.now(ZoneInfo("Africa/Lagos")) + timedelta(days=1)).replace(
        hour=9, minute=0, second=0, microsecond=0
    )
    add = f'tool: todo_add {{"title": "Call Ada", "remind_at": "{at.isoformat()}"}}'
    setup = {"notes": [{"title": "Plan", "text": "eggs"}], "todos": [{"title": "Old one"}]}
    base = {
        "prompt": add,
        "then": ['tool: notes_create {"title": "New", "content": "x"}'],
        "setup": setup,
        "timezone": "Africa/Lagos",
    }
    good = task(
        **base,
        checks=[
            {"todo": {"title": "ada", "remind_at": "tomorrow 09:00", "done": False, "count": 1}},
            {"todo": {"count": 2}},
            {"note": {"title": "^plan$", "text": "eggs"}},
            {"note": {"count": 2}},
            {"max_calls": {"todo_add": 1}},
            {"tool": "notes_create"},
        ],
    )
    bad = task(
        **base,
        checks=[
            {"todo": {"title": "ada", "remind_at": "tomorrow 10:00"}},
            {"todo": {"title": "old", "done": True}},
            {"note": {"text": "eggs", "count": 0}},
            {"max_calls": {"todo_add": 0}},
        ],
    )
    # The same time in another zone is another moment.
    elsewhere = task(
        **{**base, "timezone": "Asia/Tokyo"},
        checks=[{"todo": {"title": "ada", "remind_at": "tomorrow 09:00"}}],
    )
    res = run_tasks(
        tmp_path, "fake:tools", good, {**bad, "id": "bad"}, {**elsewhere, "id": "elsewhere"}
    )
    # Each case starts from its own notes and to-dos: nothing leaks from the one before.
    assert res["t"]["passed"], res["t"]
    assert not any(c["ok"] for c in res["bad"]["checks"])
    assert not res["elsewhere"]["passed"]


def test_a_task_gets_only_the_notes_and_todo_tools(tmp_path: Path) -> None:
    res = run_tasks(tmp_path, "fake:tools", task(prompt='tool: web_search {"query": "x"}'))
    assert "ERROR" in res["t"]["answer"]


def test_the_step_limit_is_for_the_first_message_and_must_be_reached(tmp_path: Path) -> None:
    seen: list[int] = []

    async def go() -> list[Any]:
        runner = Runner("fake:echo", None, tmp_path)
        provider = runner.app.state.registry._providers["fake"]
        stream = provider.stream

        def limited(request: Any) -> Any:
            seen.append(request.max_turns)
            if request.max_turns == 2 and "easy" not in request.user_message:
                return cut()
            return stream(request)

        async def cut() -> Any:
            yield TurnError("Stopped: this task reached its step limit (VERO_MAX_TURNS).")

        provider.stream = limited
        cases = [
            task(prompt=p, id=p, then=["continue"], max_turns=2, checks=[{"contains": "continue"}])
            for p in ("long", "easy")
        ]
        out = [await runner.run(c) for c in load_cases(_write(tmp_path / "c", cases))]
        await runner.chat.wait_for_background()
        return out

    long, easy = asyncio.run(go())
    assert seen[:2] == [2, 25]
    assert long.passed and long.status == "complete"
    # It finished within the limit: carrying on was never tested, so it doesn't count.
    assert not easy.passed and not easy.checks[-1]["ok"]


@pytest.mark.parametrize(
    ("bad", "why"),
    [
        ({**GOOD, "then": ["more"]}, "unknown fields"),
        ({**GOOD, "checks": [{"note": {"title": "a"}}]}, "bad check"),
        (task(checks=[{"note": "a"}]), "bad check"),
        (task(checks=[{"todo": {"remind_at": "soon"}}]), "bad reminder time"),
        (task(timezone="Mars/Base"), "unknown time zone"),
    ],
)
def test_bad_task_cases_are_refused(tmp_path: Path, bad: dict[str, Any], why: str) -> None:
    with pytest.raises(CaseError, match=why):
        load_cases(_write(tmp_path, [bad]))


def test_a_failed_task_shows_what_happened_in_the_report(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    case = task(
        prompt='tool: notes_create {"title": "Oops", "content": "x"}',
        checks=[{"note": {"title": "Right"}}],
    )
    cases = _write(tmp_path / "c", [case])
    args = ["--model", "fake:tools", "--grader", "none", "--cases", str(cases)]
    main([*args, "--only", "tasks"])
    out = capsys.readouterr().out
    assert "tools: notes_create" in out and '"title": "Oops"' in out
