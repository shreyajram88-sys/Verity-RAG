"""Pack text into chunks that fit the embedding model. Nothing is silently cut off."""

import re
from collections.abc import Callable, Iterable

Counter = Callable[[str], int]


def _split(block: str, fits: Callable[[str], bool]) -> Iterable[str]:
    """Break a block that is too long at sentences, then words, then characters."""
    if fits(block):
        yield block
        return
    for pattern in (r"(?<=[.!?;])\s+", r"\s+"):
        parts = re.split(pattern, block)
        if len(parts) > 1:
            for part in parts:
                yield from _split(part, fits)
            return
    middle = len(block) // 2
    yield from _split(block[:middle], fits)
    yield from _split(block[middle:], fits)


def pack(blocks: Iterable[str], context: str, max_tokens: int, count: Counter) -> list[str]:
    """Greedily join blocks under a repeated context line."""

    def render(body: list[str]) -> str:
        return "\n".join([context, *body])

    def fits(piece: str) -> bool:
        return count(render([piece])) <= max_tokens

    chunks, body = [], []
    for block in blocks:
        for piece in _split(block.strip(), fits):
            if not piece:
                continue
            if body and count(render([*body, piece])) > max_tokens:
                chunks.append(render(body))
                body = []
            body.append(piece)
    if body:
        chunks.append(render(body))
    return chunks
