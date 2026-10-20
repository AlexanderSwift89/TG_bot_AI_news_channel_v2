"""`robots.txt` as RFC 9309 reads it, and the other ways a publisher answers a robot (step DS-2.3b).

Decision R-D7, variant (б) of `docs/discovery/07-topic-policy.md` §2.2 item 7:
the rules of `robots.txt` for our agent -- and for `*` when none names it --
decide whether a page is fetched at all; an explicit refusal of AI processing
-- `noai` in the page's `<meta name="robots">` or in `X-Robots-Tag` -- and a
page behind a paywall (`isAccessibleForFree: false`) leave only the title and
the snippet of the search result: the caller decides, this module says which.
A refusal addressed to somebody else's AI crawler is recorded, so its share can
be measured (stage of optimisation), and binds nobody.

**Why not `urllib.robotparser`.** Before CPython gh-138907 (2026; in the
releases of 3.13 and 3.14 that followed, not in 3.11, the image's) it takes
the *first* rule that matches in the order of the file, where RFC 9309 §2.2.2
takes the *longest* -- with `Disallow: /news` before `Allow: /news/today`, it
closes what the site opened -- and knows neither `*` nor `$`: one site would be
read two ways by two releases. And it reads the file with a bare `urlopen` --
whatever proxy the environment names, no limit on the body, no check of the
address. Here the file comes through the fetcher, through every gate of step
2.3a (`app/discovery/fetcher.py`), and this module only reads text.

**How a file is read** (RFC 9309 §2):

- a group is one or more `user-agent` lines and the rules after them; a
  `user-agent` line after a rule starts a new group; a rule before any group,
  a line without a colon and a key the RFC does not name are ignored;
- our product token matches case-insensitively, by the token of the line
  (`AINewsDeskBot/1.0` names `AINewsDeskBot`); every group that names it is
  merged into one, and only when none does are the groups of `*`;
- a rule matches a path of the URI -- its path and query -- from the start,
  `*` standing for any characters and a final `$` for the end; both sides are
  compared percent-encoded alike (§2.2.2): an octet outside ASCII encoded, an
  encoded unreserved character decoded, the hex in upper case;
- the longest matching rule decides, `allow` on a tie; no rule matching, or
  an empty `disallow`, allows; `/robots.txt` itself is always allowed.

**What a status means** (§2.3.1): 2xx -- the rules; 4xx -- the file is
unavailable and everything is allowed; 5xx, 429, a refused or cut connection,
a file that never arrived -- the site is unreachable and nothing is allowed
(§2.3.1.4: «MUST assume complete disallow»). The fetcher keeps what it read
for 24 hours (§2.4), an unreachable answer for an hour before it asks again
-- but a read its own deadline, pacer or resolver ended is no answer of the
site and is kept for nobody -- and parses at most `ROBOTS_BYTES`, more than
the 500 KiB of §2.5.

**The page's own answer.** Read from the bytes as they came, as Latin-1: the
markup that says it is ASCII in every encoding a news site uses. The scan is
one pass over the text with `str.find` -- each character is looked at a fixed
number of times, so a page of two megabytes of unclosed `<script>` cannot make
it quadratic -- and the JSON-LD blocks are walked with a ceiling on their
nodes.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

# The most of a `robots.txt` that is parsed: RFC 9309 §2.5 asks for at least
# 500 KiB; what comes after is not read.
ROBOTS_BYTES = 512 * 1024

ALLOWED = "allowed"
DISALLOWED = "disallowed"
UNAVAILABLE = "unavailable"
UNREACHABLE = "unreachable"

NOAI = "noai"
PAYWALLED = "paywalled"

# Other robots that read pages for AI. A site that refuses them in its
# `robots.txt` says something about AI the rules for us do not: under variant
# (б) it is recorded with the page, never obeyed for our agent (`07` §2.2).
AI_CRAWLERS = (
    "GPTBot",
    "ChatGPT-User",
    "OAI-SearchBot",
    "ClaudeBot",
    "Claude-Web",
    "anthropic-ai",
    "CCBot",
    "Google-Extended",
    "PerplexityBot",
    "Bytespider",
    "Applebot-Extended",
    "cohere-ai",
    "meta-externalagent",
    "YandexAdditional",
)

_UNRESERVED = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")
_HEX = frozenset("0123456789abcdefABCDEF")
_PRODUCT_TOKEN = re.compile(r"[A-Za-z_-]+")


def normalize_path(path: str) -> str:
    """A path as RFC 9309 §2.2.2 compares it: one percent-encoding for both sides of the comparison.

    An octet outside printable ASCII is encoded; a percent-escape of an
    unreserved character is decoded; any other escape is kept, its hex in
    upper case. `*` and `$` stay as they are -- in a rule they are its syntax.
    """

    raw = path.encode("utf-8")
    out: list[str] = []
    index = 0
    while index < len(raw):
        octet = raw[index]
        if octet == 0x25 and index + 2 < len(raw) and chr(raw[index + 1]) in _HEX and chr(raw[index + 2]) in _HEX:
            value = int(raw[index + 1 : index + 3], 16)
            out.append(chr(value) if chr(value) in _UNRESERVED else f"%{value:02X}")
            index += 3
            continue
        out.append(chr(octet) if 0x20 < octet < 0x7F else f"%{octet:02X}")
        index += 1
    return "".join(out)


@dataclass(frozen=True, slots=True)
class Rule:
    """One `allow` or `disallow` line, its path normalized."""

    allow: bool
    pattern: str

    @property
    def length(self) -> int:
        """How specific the rule is: the octets of its path (§2.2.2)."""

        return len(self.pattern)

    def matches(self, path: str) -> bool:
        """Whether the rule matches `path` (normalized) from its start; `*` any characters, a final `$` the end."""

        anchored = self.pattern.endswith("$")
        pattern = self.pattern[:-1] if anchored else self.pattern
        pieces = pattern.split("*")
        if not path.startswith(pieces[0]):
            return False
        position = len(pieces[0])
        if len(pieces) == 1:
            return not anchored or position == len(path)
        for piece in pieces[1:-1]:
            found = path.find(piece, position)
            if found < 0:
                return False
            position = found + len(piece)
        last = pieces[-1]
        if anchored:
            return path.endswith(last) and len(path) - len(last) >= position
        return path.find(last, position) >= 0


@dataclass(frozen=True, slots=True)
class Group:
    agents: tuple[str, ...]
    rules: tuple[Rule, ...]


def _product_token(value: str) -> str:
    value = value.strip()
    if value.startswith("*"):
        return "*"
    match = _PRODUCT_TOKEN.match(value)
    return match.group(0).lower() if match else ""


@dataclass(frozen=True, slots=True)
class RobotsTxt:
    """The groups of one `robots.txt`, as parsed."""

    groups: tuple[Group, ...]

    @classmethod
    def parse(cls, text: str) -> RobotsTxt:
        groups: list[tuple[list[str], list[Rule]]] = []
        agents: list[str] | None = None
        rules: list[Rule] = []
        in_agents = False
        for line in text.lstrip("\ufeff").splitlines():
            line = line.split("#", 1)[0].strip()
            key, colon, value = line.partition(":")
            if not colon:
                continue
            key, value = key.strip().lower(), value.strip()
            if key == "user-agent":
                if agents is None or not in_agents:
                    agents, rules = [], []
                    groups.append((agents, rules))
                token = _product_token(value)
                if token:
                    agents.append(token)
                in_agents = True
            elif key in ("allow", "disallow"):
                in_agents = False
                if agents is None or not value:
                    # A rule before any group belongs to none; an empty one
                    # matches nothing (`Disallow:` -- everything is allowed).
                    continue
                if not value.startswith(("/", "*")):
                    value = "/" + value
                rules.append(Rule(allow=key == "allow", pattern=normalize_path(value)))
        return cls(tuple(Group(tuple(found), tuple(kept)) for found, kept in groups))

    def rules_for(self, agent: str) -> tuple[Rule, ...]:
        """The rules of every group that names `agent`, merged -- or of the groups of `*` if none does."""

        token = agent.lower()
        named = [rule for group in self.groups if token in group.agents for rule in group.rules]
        if any(token in group.agents for group in self.groups):
            return tuple(named)
        return tuple(rule for group in self.groups if "*" in group.agents for rule in group.rules)

    def allowed(self, path: str, agent: str) -> bool:
        """Whether `agent` may fetch `path` -- the path and the query of a URI."""

        target = normalize_path(path or "/")
        if target == "/robots.txt":
            return True
        best: Rule | None = None
        for rule in self.rules_for(agent):
            if rule.matches(target) and (
                best is None or rule.length > best.length or (rule.length == best.length and rule.allow)
            ):
                best = rule
        return best is None or best.allow

    def refused(self, agents: Iterable[str]) -> tuple[str, ...]:
        """Which of `agents` a group names and closes the whole site to."""

        return tuple(
            agent
            for agent in agents
            if any(agent.lower() in group.agents for group in self.groups) and not self.allowed("/", agent)
        )


@dataclass(frozen=True, slots=True)
class RobotsVerdict:
    """What `robots.txt` says of one path: may it be fetched, why, and which AI crawlers the site refuses."""

    allowed: bool
    reason: str
    ai_refused: tuple[str, ...] = ()


def robots_reachable(status: int | None) -> bool:
    """Whether the answer for `robots.txt` is one the site gave on purpose: a 2xx, or a 4xx other than 429.

    Anything else -- no answer, a 5xx, a 429, a redirect without its end --
    is unreachable (§2.3.1.4): the site is closed, and asked again sooner.
    """

    return status is not None and status != 429 and (200 <= status < 300 or 400 <= status < 500)


def robots_verdict(status: int | None, rules: RobotsTxt | str | None, path: str, agent: str) -> RobotsVerdict:
    """The verdict of RFC 9309 §2.3.1 for `path`, from the status and the rules the fetch of `robots.txt` got.

    `status` is `None` when no answer came: unreachable, as a 5xx is. `rules`
    -- the text as read, or already parsed: one fetcher reads a file once for
    every page of its origin.
    """

    if not robots_reachable(status):
        return RobotsVerdict(False, UNREACHABLE)
    assert status is not None
    if 400 <= status < 500:
        return RobotsVerdict(True, UNAVAILABLE)
    parsed = rules if isinstance(rules, RobotsTxt) else RobotsTxt.parse(rules or "")
    refused = parsed.refused(AI_CRAWLERS)
    if parsed.allowed(path, agent):
        return RobotsVerdict(True, ALLOWED, refused)
    return RobotsVerdict(False, DISALLOWED, refused)


def decode_robots(body: bytes, *, truncated: bool) -> str:
    """The text of a `robots.txt` (UTF-8, RFC 9309 §2.3): a line cut by the parsing limit is dropped whole."""

    text = body.decode("utf-8", errors="replace")
    if truncated:
        text = text[: max(text.rfind("\n"), text.rfind("\r")) + 1]
    return text


# --- the page's own answer: `noai`, a paywall -----------------------------------------------

# A directive of `X-Robots-Tag` that carries a value after a colon -- so a
# colon after it does not name a robot (Google's syntax, which the header is
# known by).
_VALUED = ("unavailable_after", "max-snippet", "max-image-preview", "max-video-preview")
_HEADER_AGENT = re.compile(r"^\s*([A-Za-z0-9_.-]+)\s*:\s*(.*)$")


def header_restrictions(values: Sequence[str] | None, agent: str) -> frozenset[str]:
    """`noai` when an `X-Robots-Tag` line says it to every robot or to `agent`.

    Each header line is one statement: `X-Robots-Tag: noai` speaks to every
    robot, `X-Robots-Tag: AINewsDeskBot: noai` to ours, `X-Robots-Tag:
    otherbot: noai` to another.
    """

    for value in values or ():
        addressee = None
        match = _HEADER_AGENT.match(value)
        if match and match.group(1).lower() not in _VALUED:
            addressee, value = match.group(1).lower(), match.group(2)
        if addressee not in (None, agent.lower()):
            continue
        if NOAI in (directive.strip().lower() for directive in value.split(",")):
            return frozenset({NOAI})
    return frozenset()


_TAG_NAME = re.compile(r"[a-z][a-z0-9-]*")
_ATTRIBUTE = re.compile(r"""([a-z_:][-a-z0-9_:.]*)\s*(?:=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+)))?""")
# How much of the JSON-LD a page carries is walked: nodes past this are not.
_JSON_NODES = 50_000


def _attributes(tag: str) -> dict[str, str]:
    found: dict[str, str] = {}
    for match in _ATTRIBUTE.finditer(tag):
        name = match.group(1)
        if name not in found:
            found[name] = next((value for value in match.group(2, 3, 4) if value is not None), "")
    return found


def _tags(text: str) -> Iterator[tuple[str, str, str]]:
    """Each element of a lower-cased page that the opt-outs live in: (name, attributes, the JSON of a script).

    One pass: the position only moves forward, every `find` starts where the
    last ended, and a tag, a comment or a script that never closes ends the
    scan -- nothing after it is a tag anyway.
    """

    position = 0
    while True:
        start = text.find("<", position)
        if start < 0:
            return
        if text.startswith("<!--", start):
            end = text.find("-->", start + 4)
            if end < 0:
                return
            position = end + 3
            continue
        end = text.find(">", start + 1)
        if end < 0:
            return
        tag = text[start + 1 : end]
        position = end + 1
        name = _TAG_NAME.match(tag)
        if name is None:
            continue
        name = name.group(0)
        if name in ("script", "style"):
            close = text.find(f"</{name}", position)
            if close < 0:
                return
            body = text[position:close] if name == "script" else ""
            position = close + len(name) + 2
            yield name, tag[len(name) :], body
            continue
        yield name, tag[len(name) :], ""


def _json_paywalled(document: Any) -> bool:
    """Whether a JSON-LD document says `isAccessibleForFree: false` anywhere in it."""

    pending = [document]
    seen = 0
    while pending and seen < _JSON_NODES:
        node = pending.pop()
        seen += 1
        if isinstance(node, Mapping):
            for key, value in node.items():
                if key == "isaccessibleforfree" and (value is False or value == "false"):
                    return True
                if isinstance(value, (Mapping, list)):
                    pending.append(value)
        elif isinstance(node, list):
            pending.extend(item for item in node if isinstance(item, (Mapping, list)))
    return False


def page_restrictions(body: bytes, agent: str) -> frozenset[str]:
    """`noai` and `paywalled` as the page's markup says them.

    `noai` -- in `<meta name="robots">` or in a `<meta>` named for `agent`.
    `paywalled` -- `isAccessibleForFree` false in the page's JSON-LD (Google's
    markup of paywalled content, a part of the page included) or in its
    microdata. Both are read case-insensitively from the bytes as Latin-1.
    """

    text = body.decode("latin-1").lower()
    names = {"robots", agent.lower()}
    found: set[str] = set()
    for name, attributes, script in _tags(text):
        if name == "meta":
            values = _attributes(attributes)
            if values.get("name", "").strip() in names and NOAI in (
                directive.strip() for directive in values.get("content", "").split(",")
            ):
                found.add(NOAI)
            if values.get("itemprop", "").strip() == "isaccessibleforfree" and values.get("content", "").strip() == "false":
                found.add(PAYWALLED)
        elif name == "link":
            values = _attributes(attributes)
            if values.get("itemprop", "").strip() == "isaccessibleforfree" and values.get("href", "").rstrip("/").endswith(
                "schema.org/false"
            ):
                found.add(PAYWALLED)
        elif name == "script" and "application/ld+json" in attributes and PAYWALLED not in found:
            try:
                document = json.loads(script)
            except (ValueError, RecursionError):
                continue
            if _json_paywalled(document):
                found.add(PAYWALLED)
    return frozenset(found)
