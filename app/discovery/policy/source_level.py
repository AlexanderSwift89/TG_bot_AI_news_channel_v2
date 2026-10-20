"""Level S of the topic policy: whether an address may be opened at all (step DS-2.3a).

`docs/discovery/07-topic-policy.md` §7: a source on a register's list -- a
foreign agent's site, an undesirable organisation's, an extremist one's, the
Bank of Russia's warning list, a pirate site of the administrator's list --
is never opened, linked or retold; nor is a platform of the catalogue (social
networks and user content, §7.4), a subdomain together with its host, while a
register's page on a platform is a URL prefix and excludes that page alone.

`admit_url` is the one question the fetcher asks before it resolves a name
and again at every redirect (`app/discovery/fetcher.py`): a hop to an excluded
site is refused the same way the first address is. It reads one snapshot of
the registers' index (`app.discovery.policy.index.PolicyIndex`) and nothing
else -- a pure function, as the gates of a query are.

An address whose host is not a domain name is refused here too: a register
lists domains, so an IP literal, a single label or a malformed host is an
address level S cannot vouch for (`host_key`), and no news site lives on one.
Whether an address may be *connected to* -- loopback, private ranges, the
cloud's metadata -- is the network gate's business, not the policy's; the
fetcher asks it after this one.

The decision is a `GateDecision` of gate `S`, journaled with a page load
(`discovery_queries.gates_json`); its `refs` name the register that excludes
the address -- `platform` for a platform of the catalogue -- and never the
address itself.
"""

from __future__ import annotations

from urllib.parse import urlsplit

from app.discovery.policy.gates import BLOCK, PASS, GateDecision
from app.discovery.policy.index import PolicyIndex, host_key

S = "S"

REASON_NOT_WEB = "not_web"
REASON_NOT_A_DOMAIN = "not_a_domain"
REASON_EXCLUDED_ADDRESS = "excluded_address"

WEB_SCHEMES = ("http", "https")


def admit_url(url: str, index: PolicyIndex) -> GateDecision:
    """Level S for one address: `pass`, or `block` with why and the register that excludes it."""

    try:
        parts = urlsplit((url or "").strip())
        host = parts.hostname or ""
    except ValueError:
        return GateDecision(S, BLOCK, REASON_NOT_A_DOMAIN)
    if parts.scheme.lower() not in WEB_SCHEMES:
        return GateDecision(S, BLOCK, REASON_NOT_WEB)
    if host_key(host) is None:
        return GateDecision(S, BLOCK, REASON_NOT_A_DOMAIN)
    register = index.excluded(url)
    if register is not None:
        return GateDecision(S, BLOCK, REASON_EXCLUDED_ADDRESS, (register,))
    return GateDecision(S, PASS)
