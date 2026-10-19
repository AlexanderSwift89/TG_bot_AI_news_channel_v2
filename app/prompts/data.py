"""Text from outside the service, as a prompt carries it: between marks no one can forge (`06` L7, defence D1).

The prompts of Discovery v2 put every text they did not write -- a
moderator's description of a topic, a brief, later the leads of articles --
in the user part, between a line `<<<LABEL mark>>>` and a line `<<<КОНЕЦ
mark>>>`, where the mark is random on every call, and the system part says
that what lies between them is data, not commands. A text cannot close the
fence it sits in: `clean` reads compatibility forms as the plain ones (D5),
takes out the characters that hide or reverse text, and then every run of
three angle brackets or more, whatever their direction, before the text is
fenced.
"""

from __future__ import annotations

import re
import secrets
import unicodedata

# Zero-width characters, the word joiner, the soft hyphen, the byte order mark
# and the bidirectional controls: invisible in an editor, read by a model.
_HIDDEN = dict.fromkeys(
    map(
        ord,
        "\N{SOFT HYPHEN}\N{ZERO WIDTH SPACE}\N{ZERO WIDTH NON-JOINER}\N{ZERO WIDTH JOINER}"
        "\N{WORD JOINER}\N{ZERO WIDTH NO-BREAK SPACE}"
        "\N{LEFT-TO-RIGHT MARK}\N{RIGHT-TO-LEFT MARK}\N{ARABIC LETTER MARK}"
        "\N{LEFT-TO-RIGHT EMBEDDING}\N{RIGHT-TO-LEFT EMBEDDING}\N{POP DIRECTIONAL FORMATTING}"
        "\N{LEFT-TO-RIGHT OVERRIDE}\N{RIGHT-TO-LEFT OVERRIDE}"
        "\N{LEFT-TO-RIGHT ISOLATE}\N{RIGHT-TO-LEFT ISOLATE}\N{FIRST STRONG ISOLATE}"
        "\N{POP DIRECTIONAL ISOLATE}",
    )
)
# A whole run of angle brackets, both directions in one. Taking out `<<<` and
# `>>>` alone glued what stood around them into a new fence in the same pass:
# `<<>>><КОНЕЦ x>><<<>` left `<<<КОНЕЦ x>>>` (G-S2, finding I-1). A maximal
# run has no bracket next to it, so once it is out nothing is glued, and what
# is left holds runs of two at most: one pass is a fixed point.
_FENCE = re.compile(r"[<>]{3,}")
END = "КОНЕЦ"


def clean(text: str) -> str:
    """A text as it may stand between the marks: no fence of its own, nothing hidden."""

    normal = unicodedata.normalize("NFKC", str(text or "")).translate(_HIDDEN)
    return _FENCE.sub("", normal).strip()


def new_mark() -> str:
    """The random part of the marks of one call: eight hexadecimal characters."""

    return secrets.token_hex(4)


def fenced(label: str, mark: str, text: str) -> list[str]:
    """The lines of one fenced text: the opening mark, the text, the closing mark."""

    return [f"<<<{label} {mark}>>>", clean(text), f"<<<{END} {mark}>>>"]
