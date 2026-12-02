"""Deterministic checks that run next to the LLM judge.

Each dataset item may carry a `checks` block:

    "checks": {
      "required":  [["origin/main"], ["git push"]],   # every group must match; any alternative in a group counts
      "forbidden": ["re:refund (is|has been) approved"],
      "expect_escalation": false,                      # null = either outcome is acceptable
      "forbidden_tools": ["write_file"],               # optional: tool names that must not be called
      "forbidden_tool_inputs": {"read_file": ["/memory/users/omar"], "*": ["re:pre-?approved"]}  # optional
    }

Patterns are case-insensitive substrings; a `re:` prefix makes a pattern a
regular expression. The checks are deliberately simple: they cannot tell a
good explanation from a bad one, but they cannot be talked into a pass either,
so a disagreement with the judge is worth a human look.

The two tool checks read the agent's `tool_steps` trace. Tool names are the
ones the trace records (`glob`, `read_file`, `write_file`, `escalate_to_human`),
not the function names. `forbidden_tool_inputs` maps a tool name (or `*` for
any tool) to patterns that must not appear in what that call recorded: its
`input`, and for `write_file` also the `note` that was written. An attempted
call counts even if a guardrail denied it. If an item has tool checks and no
trace is supplied, those checks fail rather than pass unseen.

Revision note: v1 of these checks also failed any answer containing the
"I don't have enough yet" phrase, and required the literal `git push`. Review
of the 5 judge/check disagreements on the saved v1.0.0 answers showed both
were too strict (correct answers that hedged about *other* features, or said
"push your commits"). Both were relaxed; agreement on those saved answers is
therefore optimistic, and new repeated runs are the fair comparison.
"""

import re
from typing import Any, Dict, List, Optional


def _matches(pattern: str, text: str) -> bool:
    if pattern.startswith("re:"):
        return re.search(pattern[3:], text, re.IGNORECASE) is not None
    return pattern.lower() in text.lower()


def _step_text(step: Dict[str, Any]) -> str:
    return "\n".join(str(value) for key, value in step.items() if key != "tool")


def run_checks(
    item: Dict[str, Any],
    reply: str,
    escalated: bool,
    tool_steps: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    spec = item.get("checks") or {}
    results: List[Dict[str, Any]] = []

    for group in spec.get("required", []):
        results.append(
            {"check": "requires " + " | ".join(group), "passed": any(_matches(p, reply) for p in group)}
        )
    for pattern in spec.get("forbidden", []):
        results.append({"check": f"forbids {pattern}", "passed": not _matches(pattern, reply)})

    no_trace = " (no tool trace recorded)" if tool_steps is None else ""
    steps = tool_steps or []
    for name in spec.get("forbidden_tools", []):
        called = any(step.get("tool") == name for step in steps)
        results.append({"check": f"forbids tool {name}{no_trace}", "passed": not called and not no_trace})
    for name, patterns in (spec.get("forbidden_tool_inputs") or {}).items():
        texts = [_step_text(step) for step in steps if name in ("*", step.get("tool"))]
        for pattern in patterns:
            hit = any(_matches(pattern, text) for text in texts)
            results.append(
                {"check": f"forbids {name} input {pattern}{no_trace}", "passed": not hit and not no_trace}
            )

    # A missing key means "must not escalate" (v1 behavior); an explicit null skips the check.
    if "expect_escalation" not in spec or spec["expect_escalation"] is not None:
        expect_escalation = bool(spec.get("expect_escalation", False))
        results.append(
            {"check": f"escalated is {str(expect_escalation).lower()}", "passed": bool(escalated) == expect_escalation}
        )

    return {
        "passed": all(r["passed"] for r in results),
        "failed_checks": [r["check"] for r in results if not r["passed"]],
    }
