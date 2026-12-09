"""Discovery v2: the news of any topic, from the topic's own sources and from search.

Built here module by module, wave by wave (`docs/discovery/stage2/plan.md` §2.2).
The first is `paid.py`, the only way into a paid call from this package; then
`policy/`, the topic policy as data under a version -- a package rather than
the plan's `policy.py`, so that the steps adding its gates, its topic level and
its names index each change a file of their own.
"""
