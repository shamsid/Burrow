"""Check the model's [n] citation markers against the sources it was given (M1-08).

Markers that name no source are removed, so every number the user sees opens a
real passage. The rest are renumbered in order of first use, so the answer's
sources read 1, 2, 3 even when the model cited source 5 first.
"""

from __future__ import annotations

import re

# [1], [2, 3] or [2; 3], but not a Markdown link like [1](...).
MARKER = re.compile(r"[ \t]?\[(\d{1,3}(?:\s*[,;]\s*\d{1,3})*)\](?!\()")


def renumber(text: str, source_count: int) -> tuple[str, list[int]]:
    """The text with clean markers, and the original source numbers in their new order."""
    order: list[int] = []

    def replace(match: re.Match) -> str:
        new = []
        for part in re.split(r"[,;]", match.group(1)):
            number = int(part)
            if not 1 <= number <= source_count:
                continue
            if number not in order:
                order.append(number)
            label = order.index(number) + 1
            if label not in new:
                new.append(label)
        if not new:
            return ""
        lead = match.group(0)[0] if match.group(0)[0] in " \t" else ""
        return lead + "".join(f"[{n}]" for n in new)

    return MARKER.sub(replace, text), order


def strip_thinking(text: str) -> str:
    """The answer without a reasoning model's leading <think> block.

    While the block is still open (or might be starting) nothing is shown.
    """
    stripped = text.lstrip()
    if stripped.startswith("<think>"):
        end = stripped.find("</think>")
        return "" if end < 0 else stripped[end + len("</think>") :].lstrip()
    if "<think>".startswith(stripped):
        return ""
    return text
