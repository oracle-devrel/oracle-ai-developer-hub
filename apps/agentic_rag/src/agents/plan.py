"""Turn the planner's text into steps."""
import re
import textwrap
from typing import List

_NUMBERED = re.compile(r'[#*\s]*(?:step\s+)?\d+\s*[.):](?!\d)\s*', re.IGNORECASE)
_BULLET = re.compile(r'[-*•]\s+')


def plan_steps(plan: str) -> List[str]:
    """The steps of a plan, without their numbers.

    Every step costs a search and a model call, so in a numbered or bulleted
    plan the introduction and the closing remark are left out, and the lines
    below an item stay with it. Any other plan is one step per line.
    """
    plan = textwrap.dedent(plan)
    lines = [line for line in plan.splitlines() if line.strip()]
    marker = next((m for m in (_NUMBERED, _BULLET) if any(m.match(line) for line in lines if not line[0].isspace())), None)
    if marker is None:
        return [line.strip() for line in lines]

    steps: List[str] = []
    in_item = False
    for line in plan.splitlines():
        if not line.strip():
            in_item = False
        elif not line[0].isspace() and (match := marker.match(line)):
            steps.append(line[match.end():].strip())
            in_item = True
        elif steps and (in_item or line[0].isspace() or _BULLET.match(line)):
            steps[-1] += ' ' + line.strip()
            in_item = True
    return steps
