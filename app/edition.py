"""The publication a material is written for, as the prompts name it.

Step DS-0.7b of the Discovery v2 stage 2 plan (finding 03-1.1-08,
`openspec/changes/prompt-catalogue-v1`). The prompts used to name one niche
wherever they named the publication -- «AI-издание», «канал об искусственном
интеллекте», the closing block «Что это значит для индустрии:», the empty claim
«ИИ меняет отрасль» -- so a moderator's post about mortgages was written,
edited, translated and illustrated as an AI publication's. An `Edition` holds
those phrases, and the prompt catalogue (`app/prompts/`) takes them from it.
The Dzen feed of the owner's channel describes itself with the edition too
(`feed_description_ru`, `app/api/feeds.py`).

Whose edition is whose (clarification У-5 of the stage 2 registry):
- the administrator's niche is AI -- their topic plan is the AI configuration
  -- and `AI_EDITION` carries the phrases exactly as they were, so the
  administrator's prompts are byte for byte what they were;
- a moderator has no niche of their own until the brief of wave 1 brings one
  (`edition_hint`, Б24). Until then every prompt names the rubric of the
  material: «издание новостей на тему «…»» (`rubric_edition`). Material that has
  no rubric -- the weekly digest, the source headlines -- is a news
  publication's (`NEWS_EDITION`).

The domain gate (`AI_DOMAIN_TERMS`) and the top-up «другими материалами про
ИИ» in `app/content_generation.py` are not phrases of a prompt and are not the
edition's: the top-up is the owner's own switch (`ContentGenerator.ai_top_up`,
step 0b.2 of the plan), on for the administrator and off for everybody else.
"""

from __future__ import annotations

from dataclasses import dataclass, replace


@dataclass(frozen=True, slots=True)
class Edition:
    """The niche phrases of the prompts, each in the form its slot needs."""

    # «Ты аналитический редактор {outlet_ru}» -- the genitive of the publication.
    outlet_ru: str
    # «You are the English-language editor of {outlet_en}».
    outlet_en: str
    # «автор короткой версии поста для {channel_ru}» -- the genitive of the channel.
    channel_ru: str
    # «Ты — редактор {dzen_channel_ru}» -- the same channel on Dzen.
    dzen_channel_ru: str
    # «Подготовь {digest_ru} за неделю…», and the digest's topic in the review
    # and cover prompts.
    digest_ru: str
    # «Обложка для {cover_ru}».
    cover_ru: str
    # The line that opens the closing block, letter for letter, in both
    # editions of a post. The structure parser recognises any heading of the
    # form «Что это значит[ для <слово>]:» (`app/editorial_review.py`).
    conclusion_ru: str
    conclusion_en: str
    # The example of an empty claim in the rubric's «Конкретность».
    vague_claim_ru: str
    # The channel's description in the owner's Dzen feed: what a reader of
    # Dzen is told the channel is about.
    feed_description_ru: str
    # What a niche's brief tells about its channel (`edition_hint`, Б24, step
    # DS-1.6, clarification U-12): who reads it, how its covers look, the
    # terms of its subject. Empty in every edition without a brief -- the AI
    # niche, a rubric's, the news publication's -- and a prompt names them only
    # when they are set, so those prompts stay byte for byte what they were.
    audience_ru: str = ""
    cover_style_ru: str = ""
    vocabulary_ru: str = ""


AI_EDITION = Edition(
    outlet_ru="AI-издания",
    outlet_en="an AI publication",
    channel_ru="канала об искусственном интеллекте",
    dzen_channel_ru="канала в Дзене об искусственном интеллекте",
    digest_ru="недельный AI-дайджест",
    cover_ru="AI-новостей",
    conclusion_ru="Что это значит для индустрии:",
    conclusion_en="What this means for the industry:",
    vague_claim_ru="«ИИ меняет отрасль»",
    feed_description_ru="Ежедневные материалы об искусственном интеллекте",
)

NEWS_EDITION = Edition(
    outlet_ru="новостного издания",
    outlet_en="a news publication",
    channel_ru="новостного канала",
    dzen_channel_ru="новостного канала в Дзене",
    digest_ru="недельный дайджест",
    cover_ru="новостей",
    conclusion_ru="Что это значит:",
    conclusion_en="What this means:",
    vague_claim_ru="«тема набирает обороты»",
    feed_description_ru="Ежедневные новостные материалы",
)


def rubric_edition(label_ru: str, label_en: str = "") -> Edition:
    """A publication of «новостей на тему «<рубрика>»»: a moderator's, until a brief.

    Only the phrases that name the publication change; the closing block, the
    empty claim and the digest are the news publication's -- a rubric's name
    says what a post is about, not who reads it.
    """

    subject_ru = f"новостей на тему «{label_ru}»"
    return replace(
        NEWS_EDITION,
        outlet_ru=f"издания {subject_ru}",
        outlet_en=f'a news publication on "{label_en or label_ru}"',
        channel_ru=f"канала {subject_ru}",
        dzen_channel_ru=f"канала {subject_ru} в Дзене",
    )


def niche_edition(
    *,
    subject_ru: str,
    subject_en: str,
    audience_ru: str = "",
    cover_style_ru: str = "",
    vocabulary_ru: tuple[str, ...] = (),
) -> Edition:
    """The publication a moderator's niche brief describes (`edition_hint`, Б24): theirs, in every prompt.

    `subject_ru` is the channel's subject in the genitive, without the word
    «новости» -- «рынка недвижимости Казани» -- as the brief's model is asked to
    write it (`app/prompts/brief.py`); `subject_en` -- "the Kazan real estate
    market". The closing block and the empty claim stay the news
    publication's: a subject says what the channel is about, not how a post
    ends. The audience, the style of the covers and the vocabulary reach the
    author's, the digest's and the cover's prompts.
    """

    subject = f"новостей {subject_ru}"
    return replace(
        NEWS_EDITION,
        outlet_ru=f"издания {subject}",
        outlet_en=f"a news publication on {subject_en or subject_ru}",
        channel_ru=f"канала {subject}",
        dzen_channel_ru=f"канала {subject} в Дзене",
        digest_ru=f"недельный дайджест {subject}",
        cover_ru=subject,
        # The Dzen feed names the niche too, in the nominative: the subject
        # is written to follow «новостей», so the line says «новости».
        feed_description_ru=f"Ежедневные новости {subject_ru}",
        audience_ru=audience_ru,
        cover_style_ru=cover_style_ru,
        vocabulary_ru=", ".join(term for term in vocabulary_ru if term),
    )
