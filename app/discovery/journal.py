"""The words of `discovery_queries`, the journal of the open web: one vocabulary for all its writers.

The journal is the evidence of `07` §5.4 that nothing was searched for on
purpose (decision R-D42, ADR-D03 item 8, the comment of the table in
`app/db.py`), and the administrator reads it filtered by these words
(`query_journal`, `app/api/discovery.py`). Four writers fill it, each with the
rows it alone can write:

- the query plan (`app/discovery/planner.py`, step DS-2.7): a query its gates
  stopped -- it never reaches the client;
- the search client (`app/discovery/search_client.py`, step DS-2.6): every
  query it is handed, sent or stopped at its entry, and every Wordstat
  request -- the whole of a Wordstat request's account is the client's;
- the fetcher (`app/discovery/fetcher.py`, step DS-2.3a): every page load;
- the gate of the GNews queries of v1 (`app/discovery/policy/gnews.py`, step
  DS-1.4).

A word is written here once and imported by its writers, so a filter finds
every row of its kind: a query the plan stopped and one the client sent are
both `search_deferred`, the way a plan goes out. The outcome of a page load is
the fetcher's own vocabulary (`OUTCOME_*` of `app/discovery/fetcher.py`): it
is shared with `fetch_log`, where most of the fetches are journaled.
"""

from __future__ import annotations

# What a row records (`kind`).
KIND_QUERY = "query"  # a search query: the Search API, Wordstat, GNews of v1
KIND_PAGE = "page"  # a page load: its address's hash, never the address

# The way a query goes out, or would have (`channel` of a `query` row): the
# laboratory's names (`scripts/discovery_lab/contract.py`), Wordstat beside them.
CHANNEL_SEARCH_DEFERRED = "search_deferred"  # a run's plan (R-D40), a catalogue (R-D39)
CHANNEL_SEARCH_SYNC = "search_sync"  # a top-up at the cutoff, a search again, a preview (`04` §1.2)
CHANNEL_WORDSTAT = "wordstat"  # `GetTop` for the plan of a brief's version
CHANNEL_GNEWS = "gnews"  # the GNews query of a v1 day, behind the Q gates (R-D19)

# Where the address of a page came from (`channel` of a `page` row).
CHANNEL_SEARCH = "search"  # the results of a search
CHANNEL_FEED = "feed"  # a feed of the catalogue
CHANNEL_CATALOG = "catalog"  # a probe of the catalogue
CHANNEL_OWNER = "owner"  # the owner named it

# What it was for (`purpose`).
PURPOSE_RUN = "run"  # a day's run, with its `run_id`
PURPOSE_CATALOG = "catalog"  # a catalogue being built
PURPOSE_PREVIEW = "preview"  # a preview of a topic
PURPOSE_PLAN = "plan"  # the query plan of a brief's version: Wordstat, a step of the brief (plan §2.6)
PURPOSE_V1_DAY = "v1_day"  # a day of v1

# How the gates acted (`gate_mode`): they held back what they stopped, or --
# the dry run of the GNews gate -- only wrote it down.
GATE_MODE_ENFORCE = "enforce"
GATE_MODE_LOG = "log"

# What became of a query (`outcome` of a `query` row). `sent` is written before
# the request leaves: a request that may have reached the provider, whatever
# came back (`error` and `http_status` say what did). `not_sent` -- a request
# that certainly never left, whose unit of the owner's day went back (I-D6).
# `would_block` -- a GNews query the dry run sent although a gate would stop it.
OUTCOME_BLOCKED = "blocked"
OUTCOME_SENT = "sent"
OUTCOME_NOT_SENT = "not_sent"
OUTCOME_WOULD_BLOCK = "would_block"
