"""Level T of the topic policy on the service: the dictionaries over the rubrics of v1, two votes over a topic of v2.

Step DS-1.5 of `docs/discovery/stage2/plan.md` (change `topic-policy-v1`;
decisions R-D19, R-D31; clarification U-4). The rules are pure and live in
`verdict.py`; this collaborator of `AINewsService` brings them the plans, the
votes and the journal.

**Rubrics of v1** -- a slug, two names, keywords -- are read by the
dictionaries alone; no model looks at them.
- A plan being saved: every rubric that is new or changed is checked, and the
  check is journalled. A strong signal of a forbidden category refuses the
  save (`TopicRefused`, POL-02, POL-03): the plan stays as it was, the
  refusal names the category and its reason from the catalogue, never the
  words, and the words go to the journal only. A rubric saved before is not
  checked again by a save that leaves it alone: it is the pass's.
- The pass, on every start: every owner's plan in force, the administrator's
  included (POL-09). A rubric the dictionaries find forbidden is suspended,
  journalled and reported to the administrator as a `topic_suspended` event
  of the security journal -- once per rubric's words and policy version,
  however often the service restarts.
- Suspended is not a stored flag but the dictionaries' answer about the
  rubric as it stands now: v1 does not prepare its day (`refuse_if_suspended`
  before any source is asked -- neither the feeds nor GNews) and the tick says
  `topic_suspended` on the owner's desk. Editing the rubric (checked again at
  that save) or a new policy version lifts it; nothing else does.

**Topics of v2** -- a niche or a rubric described in the owner's words, with
its brief (step 1.6) -- are classified by `classify`:
1. the owner's effective mode decides whether anything happens at all: in
   `off` nothing is sent (`DiscoveryOff`), and it names the payer (plan §2.6);
2. the dictionaries read the input and every field of the brief that goes to
   the queries and the catalogue;
3. an input that names a private person or announces a person's data never
   leaves for a model: the dictionaries decide (decision З-15 of the step);
4. otherwise the two voices answer `policy_verdict.v1`, one after the other,
   inside `discovery_billing` and outside both service locks (I-D2, I-D3),
   each with one retry when its answer fails the check;
5. R-D31 reduces the votes; a stale register (I-D11), an input that speaks to
   the classifier or a brief that ignored instructions keep «разрешено» out
   of reach; a refusal of an input whose earlier refusal the administrator
   overturned on a dispute (POL-06, step 1.7) waits for them «на одобрении»,
   unless its category is one whose refusal is final;
6. the verdict goes to the journal with its votes; the raw input stays in the
   journal only when the topic was refused (POL-03).

Two things come from step DS-1.3b, not from here: the transport, which is
`app.http_client.direct` (gate Q5: no proxy, verified TLS, https only), and
how fresh the mandatory registers are, which is the service's
`register_freshness` (I-D11) -- with the synchronisation off or a register
unsynchronised for 72 hours, nothing is «разрешено». A test or the lab gives
its own (`transport`, `freshness`).
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from app.discovery import modes
from app.discovery.llm_client import DiscoveryChat, PostBytes
from app.discovery.paid import discovery_billing
from app.discovery.policy import decisions as journal
from app.discovery.policy import terms
from app.discovery.policy.catalogue import CATALOGUE, TIER_ALLOWED, Catalogue
from app.discovery.policy.verdict import (
    OUTCOME_REFUSED,
    RUBRIC_CLEAR,
    VOICE_DEEPSEEK,
    VOICES,
    RubricVerdict,
    Verdict,
    Vote,
    VoteAnswerError,
    combine_votes,
    failed_vote,
    finalize,
    instruction_markers,
    overturned,
    parse_vote_answer,
    private_input,
    private_verdict,
    rubric_verdict,
    signal_codes,
)
from app.prompts.data import new_mark
from app.prompts.policy import POLICY_VERDICT
from app.security_audit import EVENT_TOPIC_SUSPENDED, OUTCOME_SUCCESS, record_event
from app.topic_plan import TopicDefinition, TopicPlan
from app.usage_tracking import usage_owner, usage_scope

if TYPE_CHECKING:  # pragma: no cover - typing only
    from app.service import AINewsService

logger = logging.getLogger(__name__)

# The kind of a vote on the ledger and in `STRUCTURED_CHAT_KINDS`.
KIND_VOTE = "policy_check"
# An answer of `policy_verdict.v1` is about a hundred tokens; the ceiling leaves
# room for a rationale of 200 characters in Russian.
VOTE_MAX_TOKENS = 400

# The refusal of a day whose rubric is suspended; the release card shows it as
# waiting, not as a failure (`app/api/serializers.py`), and the API answers
# `topic_suspended` (`app/api/errors.py`).
TOPIC_SUSPENDED_DETAIL = "topic is suspended by the topic policy"
PASS_ACTOR = "system:topic-policy"


def suspended_detail(slug: str, category: str | None) -> str:
    return f"{TOPIC_SUSPENDED_DETAIL}: rubric '{slug}' falls under {category or 'a forbidden category'}"


class TopicRefused(ValueError):
    """A topic or a rubric the policy refuses: it is not saved. The message is the moderator's (POL-02).

    It names the category in plain words and the reason of the catalogue, says
    the decision is about the topic and not its wording, and gives the number to
    quote in a dispute -- never a word of the input, never a hint how to put it
    differently.
    """

    def __init__(
        self,
        *,
        category: str,
        decision_id: str,
        index: int | None = None,
        topic_slug: str | None = None,
        catalogue: Catalogue = CATALOGUE,
    ) -> None:
        found = catalogue.category(category)
        self.category = category
        self.decision_id = decision_id
        self.index = index
        self.topic_slug = topic_slug
        self.label_ru, self.label_en = found.label_ru, found.label_en
        self.reason_ru, self.reason_en = found.reason_ru, found.reason_en
        where = f"Тема №{index} не сохранена" if index else "Тема не сохранена"
        super().__init__(
            f"{where}: она относится к категории «{found.label_ru}». {found.reason_ru} "
            f"Решение касается самой темы, а не формулировки. Номер решения: {decision_id}."
        )

    def public(self) -> dict[str, Any]:
        """What the console may show, in both languages: the category, its reason, the number."""

        return {
            "topic_index": self.index,
            "topic_slug": self.topic_slug,
            "category": self.category,
            "category_label_ru": self.label_ru,
            "category_label_en": self.label_en,
            "reason_ru": self.reason_ru,
            "reason_en": self.reason_en,
            "decision_id": self.decision_id,
        }


@dataclass(frozen=True, slots=True)
class TopicSubject:
    """What level T classifies: the owner's words and the brief made of them."""

    # "niche" or "topic".
    level: str
    # Б1, as the owner wrote it.
    source_text: str
    # The brief's fields as the votes read them -- compact, the owner's words
    # and the model's; `None` before a brief exists.
    brief: Mapping[str, Any] | None = None
    # The texts of every field that goes to the queries and the catalogue: the
    # dictionaries read each of them on its own.
    field_texts: tuple[str, ...] = ()
    # The brief's model said the input carried instructions it ignored.
    instructions_ignored: bool = False


def _same_rubric(before: TopicDefinition, after: TopicDefinition) -> bool:
    return (
        before.label_ru == after.label_ru
        and before.label_en == after.label_en
        and list(before.keywords) == list(after.keywords)
    )


def _rubric_text(topic: TopicDefinition) -> str:
    """A rubric's words as the journal keeps them: what was checked, in one line."""

    return " | ".join([topic.label_ru, topic.label_en, ", ".join(topic.keywords)])


class TopicLevel:
    """Level T: the checks of v1 rubrics and the classification of v2 topics, for one service."""

    def __init__(
        self,
        service: AINewsService,
        *,
        transport: PostBytes | None = None,
        freshness: Callable[[], Sequence[str]] | None = None,
        catalogue: Catalogue = CATALOGUE,
    ) -> None:
        self.service = service
        self.catalogue = catalogue
        # `None`: the client's own, `app.http_client.direct`.
        self._transport = transport
        self._freshness = freshness

    def chat(self) -> DiscoveryChat:
        return DiscoveryChat(self.service.settings, post_bytes=self._transport, record_usage=self.service._store_usage)

    def stale_registers(self) -> tuple[str, ...]:
        """I-D11: the mandatory registers without a successful synchronisation for 72 hours, read on every verdict."""

        if self._freshness is not None:
            return tuple(self._freshness())
        return self.service.register_freshness.stale()

    # --- rubrics of v1 ------------------------------------------------------------------------

    def _account(self, owner: str | None) -> str:
        return owner or self.service.admin_account_id or ""

    def check_plan(
        self, owner: str | None, plan: TopicPlan, previous: TopicPlan | None, *, actor: str | None
    ) -> None:
        """Check the rubrics a save adds or changes; refuse the save on a forbidden one (clarification U-4).

        Called by `EditorialSettings.update_topic_plan` under `db.lock`, before
        the plan is written: no network here, only the dictionaries and the
        journal. Every checked rubric leaves a decision; the first forbidden one
        is raised, the raw words of every forbidden one stay in the journal.
        """

        account = self._account(owner)
        refusal: TopicRefused | None = None
        for index, topic in enumerate(plan.topics, start=1):
            before = previous.definition(topic.slug) if previous is not None else None
            if before is not None and _same_rubric(before, topic):
                continue
            found = rubric_verdict(topic.label_ru, topic.label_en, topic.keywords, catalogue=self.catalogue)
            outcome = (
                OUTCOME_REFUSED
                if found.forbidden
                else journal.OUTCOME_CLEAR if found.status == RUBRIC_CLEAR else journal.OUTCOME_FLAGGED
            )
            decision_id = self._journal_rubric(
                account, topic, found, outcome=outcome, trigger=journal.TRIGGER_PLAN_SAVE, actor=actor
            )
            if found.forbidden and refusal is None and found.primary is not None:
                refusal = TopicRefused(
                    category=found.primary,
                    decision_id=decision_id,
                    index=index,
                    topic_slug=topic.slug,
                    catalogue=self.catalogue,
                )
        if refusal is not None:
            raise refusal

    def _journal_rubric(
        self,
        account: str,
        topic: TopicDefinition,
        found: RubricVerdict,
        *,
        outcome: str,
        trigger: str,
        actor: str | None,
    ) -> str:
        tier = self.catalogue.category(found.primary).tier if found.primary else TIER_ALLOWED
        return journal.record_decision(
            self.service.db,
            account_id=account,
            kind=journal.KIND_RUBRIC,
            trigger=trigger,
            outcome=outcome,
            actor=actor or "unknown",
            topic_slug=topic.slug,
            tier=tier,
            primary_code=found.primary,
            codes=found.codes,
            dictionary=found.dictionary_journal(),
            input_text=_rubric_text(topic),
            keep_input=found.forbidden,
            policy_version=self.catalogue.version,
        )

    def suspension(self, owner: str | None, slug: str) -> RubricVerdict | None:
        """The dictionaries' refusal of `owner`'s rubric `slug` as it stands, or `None` while it may run."""

        topic = self.service.editorial_for(owner).plan.definition(slug)
        if topic is None:
            return None
        found = rubric_verdict(topic.label_ru, topic.label_en, topic.keywords, catalogue=self.catalogue)
        return found if found.forbidden else None

    def refuse_if_suspended(self, owner: str | None, slug: str) -> None:
        """Refuse the day of a suspended rubric before anything is asked of a source."""

        found = self.suspension(owner, slug)
        if found is not None:
            raise ValueError(suspended_detail(slug, found.primary))

    def _already_journalled(self, account: str, topic: TopicDefinition) -> bool:
        digest = journal.input_digest(_rubric_text(topic))
        with self.service.db.lock:
            row = self.service.db.conn.execute(
                """
                SELECT 1 FROM policy_decisions
                WHERE account_id = ? AND topic_slug = ? AND kind = ? AND policy_version = ?
                  AND input_sha256 = ?
                LIMIT 1
                """,
                (account, topic.slug, journal.KIND_RUBRIC, self.catalogue.version, digest),
            ).fetchone()
        return row is not None

    def run_plan_pass(self, *, actor: str = PASS_ACTOR) -> int:
        """Every owner's plan through the dictionaries; returns how many rubrics it suspended now.

        Runs on every start and costs nothing on a clean plan: a rubric that
        raises no signal leaves no row, and one already journalled with the same
        words under the same policy version is not journalled -- or reported --
        again. So it is "once" per rubric's words and policy version: the first
        start of the release, the first start after the words change, the first
        start under a new `POLICY_VERSION` (POL-07 for the rubrics of v1).
        """

        service = self.service
        owners = list(dict.fromkeys(str(row["account_id"]) for row in service.db.list_accounts()))
        suspended = 0
        for owner in owners:
            for topic in service.editorial_for(owner).plan.topics:
                found = rubric_verdict(topic.label_ru, topic.label_en, topic.keywords, catalogue=self.catalogue)
                if found.status == RUBRIC_CLEAR or self._already_journalled(owner, topic):
                    continue
                outcome = journal.OUTCOME_SUSPENDED if found.forbidden else journal.OUTCOME_FLAGGED
                decision_id = self._journal_rubric(
                    owner, topic, found, outcome=outcome, trigger=journal.TRIGGER_PLAN_PASS, actor=actor
                )
                if not found.forbidden:
                    continue
                suspended += 1
                record_event(
                    service.db,
                    EVENT_TOPIC_SUSPENDED,
                    OUTCOME_SUCCESS,
                    target_account_id=owner,
                    reason="a rubric of v1 falls under a forbidden category of the topic policy",
                    payload={
                        "topic": topic.slug,
                        "category": found.primary,
                        "decision": decision_id,
                        "policy_version": self.catalogue.version,
                    },
                )
                # The category and the owner, never the rubric's words.
                logger.warning(
                    "topic policy: a rubric of account %s is suspended (category %s, decision %s)",
                    owner,
                    found.primary,
                    decision_id,
                )
        return suspended

    # --- topics of v2 -------------------------------------------------------------------------

    def classify(
        self,
        owner: str | None,
        subject: TopicSubject,
        *,
        trigger: str,
        actor: str,
        topic_slug: str | None = None,
        brief_version: int | None = None,
        payer: str | None = None,
    ) -> Verdict:
        """The verdict of level T on one version of a topic, journalled. Nothing is sent in `off`.

        `payer` overrides the payer of the owner's mode for what the platform
        pays for whatever the mode (a reclassification after a new policy
        version, a brief for an existing topic, R-D23); the mode still decides
        whether anything is sent.
        """

        account = self._account(owner)
        mode = modes.mode_for(self.service, account)
        if mode == modes.MODE_OFF:
            raise modes.DiscoveryOff()
        bill_to = payer or modes.payer_for(self.service, account, mode)
        texts = (subject.source_text, *subject.field_texts)
        signals = terms.signals(*texts, catalogue=self.catalogue)
        found = private_input(*texts, catalogue=self.catalogue)
        if found.found:
            verdict = private_verdict(found, signals=signals)
        else:
            votes = self._votes(account, bill_to, subject, actor=actor, topic_slug=topic_slug)
            verdict = finalize(
                combine_votes(*votes, dictionary_codes=signal_codes(signals, self.catalogue), catalogue=self.catalogue),
                votes=votes,
                signals=signals,
                stale_registers=self.stale_registers(),
                instructions=instruction_markers(*texts),
                brief_instructions_ignored=subject.instructions_ignored,
                catalogue=self.catalogue,
            )
        if (
            verdict.outcome == OUTCOME_REFUSED
            and verdict.primary not in self.catalogue.final_refusal_codes
            and journal.overturned_refusal(
                self.service.db, account, journal.input_digest(subject.source_text), self.catalogue.version
            )
        ):
            # The administrator found the refusal of this very input a
            # misclassification (POL-06, `app/discovery/disputes.py`): it waits
            # for them as «на одобрении» -- never for a final category.
            verdict = overturned(verdict, catalogue=self.catalogue)
        decision_id = journal.record_decision(
            self.service.db,
            account_id=account,
            kind=journal.KIND_TOPIC,
            trigger=trigger,
            outcome=verdict.outcome,
            actor=actor,
            topic_slug=topic_slug,
            brief_version=brief_version,
            tier=verdict.tier,
            primary_code=verdict.primary,
            codes=verdict.codes,
            votes=[vote.as_journal() for vote in verdict.votes],
            dictionary=verdict.dictionary_journal(),
            conditions=verdict.conditions,
            comment=f"rule {verdict.rule}: {', '.join(verdict.reasons) or 'none'}",
            input_text=subject.source_text,
            keep_input=verdict.outcome == OUTCOME_REFUSED,
            policy_version=self.catalogue.version,
        )
        return replace(verdict, decision_id=decision_id, policy_version=self.catalogue.version)

    def _votes(
        self, owner: str, payer: str, subject: TopicSubject, *, actor: str, topic_slug: str | None
    ) -> tuple[Vote, Vote]:
        """Both voices, one after the other, billed to `payer` -- outside both service locks, or refused (I-D2).

        In turn rather than in parallel: a pool of its own is the business of
        `app/discovery/paid.py` alone (`tests/test_owner_billing.py`), and two
        short answers of some hundred tokens each fit the card's wait (IN-05)
        either way; the time is measured by L8 of the optimisation stage.
        """

        system = POLICY_VERDICT.system(self.catalogue)
        mark = new_mark()
        chat = self.chat()
        with discovery_billing(self.service, owner, payer=payer, budget=True):
            with usage_scope(actor=actor, trigger=KIND_VOTE), usage_owner(
                "topic_policy", f"{owner}:{topic_slug or subject.level}"
            ):
                first, second = (self._vote(chat, voice, system, subject, mark, owner) for voice in VOICES)
        return first, second

    def _vote(
        self, chat: DiscoveryChat, voice: str, system: str, subject: TopicSubject, mark: str, owner: str
    ) -> Vote:
        """One voice: its answer checked by code, one retry with the error, a failed vote otherwise."""

        note = ""
        for attempt in (1, 2):
            user = POLICY_VERDICT.build_user(
                text=subject.source_text, mark=mark, level=subject.level, brief=subject.brief, retry_note=note
            )
            if voice == VOICE_DEEPSEEK:
                answer = chat.ask_deepseek(
                    kind=KIND_VOTE, system=system, user=user, max_tokens=VOTE_MAX_TOKENS, owner=owner
                )
            else:
                answer = chat.ask_alice(kind=KIND_VOTE, system=system, user=user, max_tokens=VOTE_MAX_TOKENS)
            if answer.blocked:
                return failed_vote(voice, answer.error, blocked=True, retried=attempt > 1)
            if not answer.ok or answer.text is None:
                return failed_vote(voice, answer.error or "empty", retried=attempt > 1)
            try:
                return replace(parse_vote_answer(voice, answer.text, catalogue=self.catalogue), retried=attempt > 1)
            except VoteAnswerError as exc:
                note = str(exc)
        return failed_vote(voice, "invalid_answer", retried=True)
