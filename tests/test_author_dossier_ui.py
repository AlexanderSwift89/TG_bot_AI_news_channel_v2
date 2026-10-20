"""The author's dossier in the console's quality panel (`post-author-dossier-v1`).

The panel draws the stored record (`dossier_record`, `app/dossier.py`): the
verdict on the thesis and how many questions kept an answer in the heading,
the answers with their status and sources, the quotes, what the check
dropped -- or why there is no dossier. Rendered in node on a stub DOM, as the
knowledge sheet's panel is (`tests/test_structured_answers.py`).
"""

from __future__ import annotations

import json

from tests import _frontend as fe

_DOM = (
    "function el(tag) { return { tag, className: '', textContent: '', children: [],"
    " appendChild(c) { this.children.push(c); return c; }, append(...c) { this.children.push(...c); } }; }\n"
    "globalThis.document = { createElement: el };\n"
    # A translation differs from its key, as in the console.
    "function t(key, vars) { return vars ? `[${key}] ${JSON.stringify(vars)}` : `[${key}]`; }\n"
    "function flat(node) { return [node.textContent, ...node.children.flatMap(flat)].filter(Boolean); }\n"
)

DOSSIER = {
    "thesis": "Агенты выходят из пилотов там, где их действия пишутся в журнал.",
    "verdict": "narrow",
    "revised": True,
    "answers": [
        {"question": "mechanism", "status": "answered", "answer": "Агенты закрывают 40% обращений.",
         "explain": "Агент сам выбирает шаг.", "sources": [1]},
        {"question": "proof", "status": "partial", "answer": "Банк перевёл агентов в работу.", "explain": "",
         "sources": [1, 2]},
        {"question": "novelty", "status": "not_in_sources", "answer": "", "explain": "", "sources": []},
    ],
    "quotes": [{"question": "mechanism", "source": 1, "quote": "закрывают 40% обращений"}],
    "dropped": {"quotes": 2, "explain": 1},
}


def _render(record: dict[str, object]) -> list[str]:
    script = fe.function_body(fe.app_js(), "function renderAuthorDossier(", "function renderReviewChain(")
    run = (
        f"const panel = el('div'); renderAuthorDossier(panel, {json.dumps(record, ensure_ascii=False)});"
        " console.log(JSON.stringify(flat(panel)));"
    )
    return json.loads(fe.run_node(_DOM + script + "\n" + run))


def test_the_heading_says_the_verdict_how_many_answered_and_what_was_dropped() -> None:
    lines = _render({"enabled": True, "reason": "", "error": "", "dossier": DOSSIER})

    assert lines[0] == (
        "[review.dossier.title]: [review.dossier.verdict.narrow] · "
        '[review.dossier.answered] {"count":2,"total":3} · [review.dossier.droppedCount] {"count":3}'
    )


def test_the_panel_draws_the_thesis_the_answers_and_the_quotes() -> None:
    lines = _render({"enabled": True, "reason": "", "error": "", "dossier": DOSSIER})
    text = "\n".join(lines)

    assert "[review.dossier.thesisRevised]" in text and DOSSIER["thesis"] in text
    assert '"sources":"1, 2"' in text and "Банк перевёл агентов в работу." in text
    assert '"label":"[review.dossier.slot.novelty]","status":"[review.dossier.status.not_in_sources]"' in text
    assert "Агент сам выбирает шаг." in text
    assert '"source":1,"quote":"закрывают 40% обращений"' in text
    assert "[review.dossier.dropped]" in text


def test_the_panel_says_why_there_is_no_dossier() -> None:
    lines = _render({"enabled": True, "dossier": None, "reason": "unparseable", "error": "no JSON"})

    assert lines[0] == "[review.dossier.title]: [review.dossier.reason.unparseable]"
    assert "no JSON" in lines


def test_a_draft_without_a_record_draws_nothing() -> None:
    assert _render(None) == []  # type: ignore[arg-type]


def test_the_console_reads_the_dossier_and_has_both_dictionaries() -> None:
    page = fe.document()
    dictionaries = fe.i18n()

    assert "dossier: draft.dossier" in page
    assert "renderAuthorDossier(panel, extras && extras.dossier)" in page
    for key in (
        "review.dossier.title",
        "review.dossier.verdict.holds",
        "review.dossier.verdict.narrow",
        "review.dossier.verdict.fails",
        "review.dossier.status.not_in_sources",
        "review.dossier.reason.no_sheet",
        "review.dossier.reason.thin_sources",
        "review.dossier.reason.no_answer",
        "review.dossier.reason.unparseable",
        "review.dossier.reason.veto",
    ):
        assert dictionaries.count(f'"{key}"') == 2, key
