"""The content of the topic policy, as literals: no function, no import, no expression to evaluate.

Every module here is a docstring and assignments of literal values -- strings,
numbers, booleans, `None`, and tuples, lists and dicts of them -- so the policy
reads as a table and changes as data. `tests/test_policy_catalogue.py` holds
each module to that (every value passes `ast.literal_eval`) and records the
sha256 of every part under `POLICY_VERSION`: changing any value here needs a
new version in `app/discovery/policy/catalogue.py`, which also checks the
shape at import.

Codes are Cyrillic, as in `docs/discovery/07-topic-policy.md`: «З-01»,
«О-01», «МП-1». Russian texts are data and stay Russian; a field ending in
`_en` is the English edition of the field ending in `_ru`.

The package is `content`, not `data`: `.gitignore` drops every directory named
`data/` -- the runtime database lives in one -- and a policy that git never
saw would be no policy at all.
"""
