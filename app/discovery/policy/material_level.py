"""Level M of the topic policy: what a page itself is (steps DS-2.4 and DS-3.4). Gate Q8 first.

`docs/discovery/07-topic-policy.md` §5.3: a material with the signs of «З-01»
(extremism), «З-02» (terrorism) or «З-03» (an undesirable organisation) is
dropped at once, and the journal keeps the hash of its address and the
category -- nothing else: storing an extremist material is what article 20.29
of the Code of Administrative Offences punishes, and there is no reason to
keep one (gate Q8). The extraction of step 2.4 asks it of every page and of
every feed entry before anything of it is kept (`app/discovery/extract.py`,
`app/discovery/feeds.py`); the rest of level M -- the dictionaries and the
names over the whole pool (`MaterialGate.level_m`, step 3.4) -- stands beside
it, and the model's grade adds its flags to what level M set (L3).

**What Q8 reads here** -- the signs that name the material itself, read
without a model, the way the gates of a query read them
(`app.discovery.policy.gates`), over the material's titles (the page's
`<title>`, `og:title`, first heading and JSON-LD headline, the search
result's, the feed entry's) and its publisher:

- a title of the federal list of extremist materials (`QueryGates.q3b`, the
  reading gate Q6 applies to a search result's title) -- «З-01»;
- a word of getting a material next to a name of the registers
  (`QueryGates.q3a`, its names) -- the category of the register the name is
  on: «скачать обращение <организации из перечня>»;
- a publisher that *is* an organisation of those registers: the site's own
  name equal to a listed name as a key, not a word inside it.

**What it does not read here: the dictionaries.** A report of an extremism
case names the banned leaflets and the court in one headline -- «Суд признал
листовки экстремистскими» -- which is a word of getting a material next to the
subject of «З-01» for gate Q3(a) and a strong signal of the dictionaries; the
topics of «О-04» are made of such reports (`07` §1.4), and the risk of that
reading is already in the backlog of the stage (`stage2/00-registry.md`).
Telling the material from the news about it takes the model's grade, which
level M gets in step 3.4; dropped here, a court report would be lost with no
model to ask. Nor is the text read: the same holds for every sentence of it.

**The rest of level M** (step DS-3.4, `07` §1.2: «признаки запрещённых
категорий; упоминания организаций и лиц из перечней ... словари и сущности на
всём пуле, LLM — пакетом на топ-K»). `level_m` reads a candidate as it comes
into a run -- a search result, a feed entry -- when its page is extracted, and
once more at the cutoff by the registers of that moment (`07` §1.2, principle
6). What it gives (`MaterialCheck`):

- **a forbidden category** -- the strictest «З» of an *operational* strong
  signal of the dictionaries on the material's titles or its lead: a strong
  phrase of the category, or an intent of how to make, where to get, how to use
  or bypass, what to watch, how to join, a glorification -- next to its subject
  (`content/dictionaries.py`). The material leaves the run at once, as Q8's
  does: never embedded, never graded, never in the pool, its text not kept; the
  run counts it and the journal row of its page load names the category --
  codes, never a word of it. The intent group `material` (download, book,
  leaflet, speech, «полный текст») is gate Q3(a)'s: a query that seeks a
  material. In a headline it is how a report of a court or a ban is written --
  «суд признал листовки экстремистскими» -- so here a signal it alone makes
  strong counts as a weak one: the material needs the model's grade, and the
  model's «З» takes it out (what gate Q8 left to this step);
- **the categories touched** (`codes`) -- every category whose dictionary
  recognised the titles or the lead, weak or strong. The restricted ones are
  flags of the material («О-…»), the priors the model's grade only adds to
  (defence D10 of `06` L3.4); a weak «З» is no flag -- «наркология» is a twin of
  «З-04», not the thing -- but any code at all leaves the material unclean:
  without the model's grade it stays out of the issue (`07` §1.2, «проходит,
  если чисты уровни S и словари M»);
- **«нужна пометка»** (`label_needed`) -- a name of the registers that calls
  for a mark (an extremist, terrorist or undesirable organisation, a foreign
  agent: `IndexedName.mark_kind`), or an organisation of the marks of v1
  (`app/policy_marks.py`, its aliases and cases), in the titles, the lead or
  the full text, or the material on its domain. No penalty of the ranking
  (`07`, «Передать ролям», role 5): the author and the moderator are told.
  A name is read as level P reads it (`app.discovery.policy.mentions`, step
  DS-4.4b): an organisation's name of several words, a one-word name in the
  forms of its declension -- never a word that only begins like it -- and a
  person in any order of «Фамилия Имя Отчество». Level P footnotes the first
  and asks the administrator about the other two; here each is «нужна
  пометка» alike, so a candidate is flagged exactly when its post may need one.

**Why the dictionaries read the titles and the lead, and not the full text.**
They are the policy's words for a topic -- a request of a few lines -- and a
strong signal is an intent next to a subject. In the body of a report the same
pair is a quotation: the court report quotes the charge, the crime report the
method. Read there, every such report would leave the pool with no model to
ask. The titles and the lead say what a material *is* -- they are what its
vector reads and what the model's card shows -- and a page that is the
forbidden thing says so there. The names are different: a mention anywhere in
the text needs its mark, so the names index reads the full text too.

Pure: one snapshot of the registers' index, compiled once (`MaterialGate`),
and nothing read or written while a material is checked.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from app.discovery.policy.catalogue import (
    CATALOGUE,
    FORBIDDEN_CODES,
    RESTRICTED_CODES,
    TIER_FORBIDDEN,
    Catalogue,
)
from app.discovery.policy.gates import BLOCK, PASS, GateDecision, QueryGates
from app.discovery.policy.index import ENTITY_ORGANISATION, PolicyIndex, name_key
from app.discovery.policy.mentions import MentionIndex
from app.discovery.policy.terms import SIGNAL_STRONG, reader
from app.policy_marks import policy_marks
from app.prompts.grades import LABEL_NEEDED

Q8 = "Q8"
M = "M"

# «З-01», «З-02», «З-03» -- taken from the catalogue's codes, so a Latin letter
# typed for a Cyrillic one cannot slip in.
Q8_CODES = FORBIDDEN_CODES[:3]
EXTREMISM, TERRORISM, UNDESIRABLE = Q8_CODES

# The registers whose names and titles are the materials of Q8, by category.
# The foreign agents and the Bank of Russia's warning list call for a mark or
# an exclusion of the source (levels P and S), never for Q8.
REGISTER_CATEGORIES: Mapping[str, str] = {
    "extremist_orgs": EXTREMISM,
    "extremist_materials": EXTREMISM,
    "terrorist_orgs": TERRORISM,
    "undesirable": UNDESIRABLE,
}

REASON_FEDERAL_TITLE = "federal_title"
REASON_MATERIAL_OF_LISTED = "material_of_listed"
REASON_LISTED_PUBLISHER = "listed_publisher"
# Why level M took a material out of a run: its dictionaries, or the model's grade (L3).
REASON_DICTIONARY = "dictionary"
REASON_GRADE = "grade"

# A title is a title: what is longer is not read past this.
MAX_TITLE_CHARS = 400
# The lead of a pool (R-D29); what is longer is not the lead.
MAX_LEAD_CHARS = 600
# The intent group of gate Q3(a), which a headline of a report uses too.
MATERIAL_GROUP = "material"


def _listed_category(refs: Iterable[str]) -> str | None:
    """The category of Q8 of the first name of the registers among a gate's refs (`register:entry`)."""

    for ref in refs:
        register, _, entry = ref.partition(":")
        if entry and register in REGISTER_CATEGORIES:
            return REGISTER_CATEGORIES[register]
    return None


def _blocked(reason: str, category: str) -> GateDecision:
    return GateDecision(Q8, BLOCK, reason, (category,))


_RESTRICTED = frozenset(RESTRICTED_CODES)


@dataclass(frozen=True, slots=True)
class MaterialCheck:
    """What level M found in one material: the category it leaves for, the categories it touches, a mark.

    `forbidden` -- the «З» an operational strong signal names, the strictest;
    `None` while there is none. `codes` -- every category the dictionaries
    recognised on the titles or the lead, in the catalogue's order.
    `label_needed` -- a name that calls for a mark, anywhere in the material.
    """

    forbidden: str | None = None
    codes: tuple[str, ...] = ()
    label_needed: bool = False

    @property
    def restricted(self) -> tuple[str, ...]:
        """The restricted categories among `codes`: the flags «О-…» of the material."""
        return tuple(code for code in self.codes if code in _RESTRICTED)

    @property
    def flags(self) -> tuple[str, ...]:
        """The priors of the material's row (`candidates.flags_json`): «О-…» and `label_needed`. Never a «З»: that leaves."""
        return (*self.restricted, *((LABEL_NEEDED,) if self.label_needed else ()))

    @property
    def clean(self) -> bool:
        """Whether no dictionary recognised anything: only such a material may pass without the model's grade."""
        return not self.codes

    def decision(self) -> GateDecision:
        """Level M for the journal row of a page load: `block` with the category, or `pass` with the flags -- codes."""

        if self.forbidden is not None:
            return GateDecision(M, BLOCK, REASON_DICTIONARY, (self.forbidden,))
        return GateDecision(M, PASS, None, self.flags)


class MaterialGate:
    """Gate Q8 and the rest of level M over one snapshot of the registers' index, compiled once for many materials.

    What only level M needs -- the names that call for a mark, the index of the
    dictionaries -- is compiled when it is first asked for: the feeds and the
    catalogue ask this gate Q8 alone.
    """

    def __init__(self, index: PolicyIndex, catalogue: Catalogue = CATALOGUE) -> None:
        self.index = index
        self.catalogue = catalogue
        self.gates = QueryGates(index, catalogue)
        self.publishers: dict[str, str] = {}
        for name in index.names:
            category = REGISTER_CATEGORIES.get(name.register)
            if category is not None and name.entity_kind == ENTITY_ORGANISATION and name.normalized:
                self.publishers.setdefault(name.normalized, category)
        self._marked: MentionIndex | None = None
        self._operational: dict[str, frozenset[str]] | None = None

    @property
    def marked(self) -> MentionIndex:
        """The names of the registers that call for a mark -- organisations, people, resources -- as level P reads them."""

        if self._marked is None:
            self._marked = MentionIndex(name for name in self.index.names if name.mark_kind and name.normalized)
        return self._marked

    def _operational_terms(self) -> dict[str, frozenset[str]]:
        """By forbidden category: its strong phrases and the intents of every group but `material`."""

        if self._operational is None:
            found: dict[str, frozenset[str]] = {}
            for dictionary in self.catalogue.dictionaries:
                if self.catalogue.category(dictionary.code).tier != TIER_FORBIDDEN:
                    continue
                intents = {
                    term
                    for group in dictionary.intent_groups
                    if group != MATERIAL_GROUP
                    for term in self.catalogue.intent_groups[group]
                }
                found[dictionary.code] = frozenset((*dictionary.strong, *intents))
            self._operational = found
        return self._operational

    def level_m(
        self,
        *,
        titles: Iterable[str | None],
        lead: str | None = None,
        text: str | None = None,
        urls: Iterable[str | None] = (),
    ) -> MaterialCheck:
        """Level M of one material: the dictionaries on its titles and lead, the names on those and its full text."""

        heads = [raw[:MAX_TITLE_CHARS] for raw in dict.fromkeys(title.strip() for title in titles if title and title.strip())]
        about = [*heads, *([lead[:MAX_LEAD_CHARS]] if lead and lead.strip() else [])]
        signals = reader(self.catalogue).signals(*about) if about else ()
        operational = self._operational_terms()
        forbidden = next(
            (
                signal.code
                for signal in signals
                if signal.strength == SIGNAL_STRONG and operational.get(signal.code, frozenset()) & set(signal.terms)
            ),
            None,
        )
        texts = [*about, *([text] if text else [])]
        named = bool(self.marked.mentions(texts)) if self.marked else False
        if not named:
            named = bool(policy_marks(texts, language="ru", urls=[url for url in urls if url]))
        return MaterialCheck(forbidden=forbidden, codes=tuple(signal.code for signal in signals), label_needed=named)

    def q8(self, *, titles: Iterable[str | None], publisher: str | None = None) -> GateDecision:
        """`pass`, or `block` with the reason and the category -- the only ref, the one the journal keeps."""

        for raw in dict.fromkeys(title.strip() for title in titles if title and title.strip()):
            title = raw[:MAX_TITLE_CHARS]
            if self.gates.q3b(title).blocks:
                return _blocked(REASON_FEDERAL_TITLE, EXTREMISM)
            # Only the names of the gate's refs: its subjects of «З-01»..«З-03» are
            # the dictionaries' reading, which waits for the model (step 3.4).
            near = self.gates.q3a(title)
            category = _listed_category(near.refs) if near.blocks else None
            if category is not None:
                return _blocked(REASON_MATERIAL_OF_LISTED, category)
        key = name_key(publisher[:MAX_TITLE_CHARS]) if publisher else ""
        if key and key in self.publishers:
            return _blocked(REASON_LISTED_PUBLISHER, self.publishers[key])
        return GateDecision(Q8, PASS)


def journal_entry(decision: GateDecision) -> dict[str, object]:
    """Gate Q8 or level M as `discovery_queries.gates_json` keeps it: the outcome, the reason, the codes."""

    entry: dict[str, object] = {"outcome": decision.outcome}
    if decision.reason:
        entry["reason"] = decision.reason
    if decision.refs:
        entry["refs"] = list(decision.refs)
    return entry
