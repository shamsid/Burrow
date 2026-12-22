"""Build the prompt and fit it to the model's context (M1-11).

Token counts come from the chat model itself. Passages go in by rank until the
next one wouldn't fit; the rest are dropped and counted, so the screen can say
how many were left out. Earlier turns of the chat fill what room is left,
newest first. Nothing is ever cut silently.
"""

from __future__ import annotations

from dataclasses import dataclass

from burrow_engine.models.chat import ChatModel
from burrow_engine.search.service import Hit

SYSTEM_PROMPT = (
    "You answer questions using only the numbered sources in the user's message. "
    "They come from the user's own documents. "
    "After every claim, cite the sources it rests on with their numbers in square "
    "brackets, like [1] or [2][3]. Never cite a number that isn't listed. "
    "A file's first passage often says who sent it and when. "
    "If the sources don't answer the question, say that you couldn't find it in "
    "the documents instead of guessing. "
    "Answer in the language of the question. "
    "Shape the answer to what was asked: "
    "for one fact, like a name, date or amount, give it in one short sentence; "
    "for several records with the same fields, like transactions, payments or line "
    "items, give a Markdown table with a header row, one row per record, and the "
    "dates and amounts exactly as the source writes them; "
    "for steps, use a numbered list, and for several separate points, a bulleted list; "
    "for code or commands, use a fenced code block; "
    "otherwise, write short paragraphs."
)

HISTORY_MESSAGES = 6  # the last three questions and answers, at most
OVERHEAD_TOKENS = 64  # chat template tokens around each message


class ContextTooSmall(ValueError):
    """Not even one passage fits next to the question."""


@dataclass
class Prompt:
    messages: list[dict]
    kept: list[Hit]
    dropped: int
    tokens_in: int
    max_tokens: int


def source_label(hit: Hit) -> str:
    parts = [hit.file_name]
    if hit.page_start is not None:
        if hit.page_end is not None and hit.page_end != hit.page_start:
            parts.append(f"pages {hit.page_start} to {hit.page_end}")
        else:
            parts.append(f"page {hit.page_start}")
    if hit.heading_path:
        parts.append(hit.heading_path)
    return ", ".join(parts)


def render_source(number: int, hit: Hit) -> str:
    return f"[{number}] {source_label(hit)}\n{hit.text.strip()}\n"


def question_block(sources: str, question: str) -> str:
    return f"Sources:\n\n{sources}\nQuestion: {question.strip()}"


def answer_reserve(context_length: int) -> int:
    return max(256, min(1024, context_length // 4))


def build(
    model: ChatModel,
    question: str,
    hits: list[Hit],
    history: list[dict] | None = None,
    system: str = SYSTEM_PROMPT,
) -> Prompt:
    """Fit passages (by rank) and then history (newest first) to the model's context."""
    reserve = answer_reserve(model.context_length)
    used = (
        model.count_tokens(system)
        + model.count_tokens(question_block("", question))
        + 3 * OVERHEAD_TOKENS
    )
    room = model.context_length - reserve - used

    kept: list[Hit] = []
    blocks: list[str] = []
    for hit in hits:
        block = render_source(len(kept) + 1, hit)
        cost = model.count_tokens(block)
        if cost > room:
            break  # keep rank order: a lower passage never jumps a dropped one
        kept.append(hit)
        blocks.append(block)
        room -= cost
        used += cost
    if hits and not kept:
        raise ContextTooSmall("The question and the first passage don't fit the model")

    earlier: list[dict] = []
    for message in reversed((history or [])[-HISTORY_MESSAGES:]):
        cost = model.count_tokens(message["content"]) + OVERHEAD_TOKENS
        if cost > room:
            break
        earlier.insert(0, {"role": message["role"], "content": message["content"]})
        room -= cost
        used += cost
    # A chat must start with a question, not an answer.
    while earlier and earlier[0]["role"] != "user":
        earlier.pop(0)

    messages = [
        {"role": "system", "content": system},
        *earlier,
        {"role": "user", "content": question_block("\n".join(blocks), question)},
    ]
    return Prompt(
        messages=messages,
        kept=kept,
        dropped=len(hits) - len(kept),
        tokens_in=used,
        max_tokens=reserve,
    )
