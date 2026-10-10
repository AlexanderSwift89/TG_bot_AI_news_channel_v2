"""What a reader is told about how a post or a digest was made.

Every public copy of a material -- the message in a MAX or Telegram channel,
the Dzen item, the `/news` and `/digest` pages, the site card, the channel
showcase card -- ends with one line saying that a model prepared it and that it
may contain inaccuracies. The providers ask for it: DeepSeek's Open Platform
Terms of Service 8.1 (tell end users the output is AI-generated and may
contain errors), Sber's AI acceptable-use policy 5.1 for GigaChat (say that
distributed content was made with an AI service), and Yandex AI Studio's
terms 3.11.4 for the Alice AI ART covers (do not pass generated content off
as human work). The wording is the owner's (decision 19,
`ai-content-disclosure-v1`); the terms as read are in that change's design.

The line names no model. DeepSeek's terms 5.2 and AI Studio's 3.11.5 restrict
using their names, and the disclosure does not need them; the console and the
API field `generated_by` keep the names for the editors.

The rule reads the provenance the generator already records. Only the local
providers make something no model made -- the template text and the SVG cover
-- so anything else, an empty provenance included, counts as a model's: a
record older than the provider fields gets a line it may not strictly need,
which breaks no terms, where a missing line would. A cover is disclosed only
when the copy carries one: a message without a picture does not call a
picture the work of AI.

The service words the channels, Dzen and the pages here, in Russian; the site
and the showcase word the same kind through their own dictionaries
(`common.aiDisclosure*` in `i18n.js`, `aiDisclosure*` in
`channel-showcase.js`), and `tests/test_ai_disclosure.py` keeps the Russian
line one line in all three places.
"""

from __future__ import annotations

# The provider id of the template text and of the SVG cover
# (`CONTENT_PROVIDER_CHOICES`, `IMAGE_PROVIDER_CHOICES`): the one id that does
# not mean a model.
LOCAL_PROVIDER = "local"

AI_DISCLOSURE_TEXT_AND_COVER = "text_and_cover"
AI_DISCLOSURE_TEXT = "text"
AI_DISCLOSURE_COVER = "cover"

AI_DISCLOSURE_RU = {
    AI_DISCLOSURE_TEXT_AND_COVER: "Текст и обложка подготовлены с помощью ИИ и могут содержать неточности",
    AI_DISCLOSURE_TEXT: "Текст подготовлен с помощью ИИ и может содержать неточности",
    AI_DISCLOSURE_COVER: "Обложка подготовлена с помощью ИИ и может содержать неточности",
}


def ai_disclosure_kind(
    content_provider: str | None, image_provider: str | None, *, has_cover: bool
) -> str | None:
    """`text_and_cover`, `text`, `cover`, or `None` when no model made anything.

    `has_cover` is whether this copy carries a picture -- for an outbound
    surface, whether the cover has an address the surface can fetch.
    """

    text = (content_provider or "") != LOCAL_PROVIDER
    cover = has_cover and (image_provider or "") != LOCAL_PROVIDER
    if text and cover:
        return AI_DISCLOSURE_TEXT_AND_COVER
    if text:
        return AI_DISCLOSURE_TEXT
    if cover:
        return AI_DISCLOSURE_COVER
    return None


def ai_disclosure_ru(
    content_provider: str | None, image_provider: str | None, *, has_cover: bool
) -> str:
    """The Russian line for a copy, or "" when there is nothing to disclose."""

    kind = ai_disclosure_kind(content_provider, image_provider, has_cover=has_cover)
    return AI_DISCLOSURE_RU[kind] if kind else ""
