"""Level M of the topic policy: what a page itself is (steps DS-2.4 and DS-3.4). Gate Q8 first.

`docs/discovery/07-topic-policy.md` §5.3: a material with the signs of «З-01»
(extremism), «З-02» (terrorism) or «З-03» (an undesirable organisation) is
dropped at once, and the journal keeps the hash of its address and the
category -- nothing else: storing an extremist material is what article 20.29
of the Code of Administrative Offences punishes, and there is no reason to
keep one (gate Q8). The extraction of step 2.4 asks it of every page and of
every feed entry before anything of it is kept (`app/discovery/extract.py`,
`app/discovery/feeds.py`); the rest of level M -- the dictionaries and the
names over the whole pool, the flags of the model's grade, «нужна пометка» --
is step 3.4's and lands beside this.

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

Pure: one snapshot of the registers' index, compiled once (`MaterialGate`),
and nothing read or written while a material is checked.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from app.discovery.policy.catalogue import CATALOGUE, FORBIDDEN_CODES, Catalogue
from app.discovery.policy.gates import BLOCK, PASS, GateDecision, QueryGates
from app.discovery.policy.index import ENTITY_ORGANISATION, PolicyIndex, name_key

Q8 = "Q8"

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

# A title is a title: what is longer is not read past this.
MAX_TITLE_CHARS = 400


def _listed_category(refs: Iterable[str]) -> str | None:
    """The category of Q8 of the first name of the registers among a gate's refs (`register:entry`)."""

    for ref in refs:
        register, _, entry = ref.partition(":")
        if entry and register in REGISTER_CATEGORIES:
            return REGISTER_CATEGORIES[register]
    return None


def _blocked(reason: str, category: str) -> GateDecision:
    return GateDecision(Q8, BLOCK, reason, (category,))


class MaterialGate:
    """Gate Q8 over one snapshot of the registers' index, compiled once for many materials."""

    def __init__(self, index: PolicyIndex, catalogue: Catalogue = CATALOGUE) -> None:
        self.gates = QueryGates(index, catalogue)
        self.publishers: dict[str, str] = {}
        for name in index.names:
            category = REGISTER_CATEGORIES.get(name.register)
            if category is not None and name.entity_kind == ENTITY_ORGANISATION and name.normalized:
                self.publishers.setdefault(name.normalized, category)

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
    """Gate Q8 as `discovery_queries.gates_json` keeps it: the outcome, the reason, the category."""

    entry: dict[str, object] = {"outcome": decision.outcome}
    if decision.reason:
        entry["reason"] = decision.reason
    if decision.refs:
        entry["refs"] = list(decision.refs)
    return entry
