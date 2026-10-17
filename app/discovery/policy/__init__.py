"""The topic policy of Discovery v2: data under a version, and the code that reads it.

Policy v0 is a document, `docs/discovery/07-topic-policy.md`; this package is
policy v1, the same policy in code (decision R-D4; step DS-1.2 of
`docs/discovery/stage2/plan.md`, change `openspec/changes/topic-policy-v1`).

- `content/` -- the content as literals: the categories and their texts, the
  harmless twins, the material rules, the approval conditions, the
  dictionaries, the search rules, the registers and the excluded platforms.
  Role 12 edits it, under a new version.
- `catalogue.py` -- assembles the data into `CATALOGUE`, refuses a malformed
  catalogue at import, gives it `POLICY_VERSION` and a fingerprint, and says
  when a verdict given under one version no longer holds.
- `terms.py` -- how a dictionary reads a text.

The parts of the policy that act -- the gates Q1-Q9 (step 1.4), the
classification of a topic at level T (step 1.5), the names index of the
registers (step 1.3b), level P of a post (step 4.4b, `post_level.py`; the
reading of a name it shares with level M, `mentions.py`; a material's texts
and the administrator's decisions, `mention_check.py`) -- arrive as modules
of their own beside these, so that each step changes its own file.
"""

from app.discovery.policy.catalogue import CATALOGUE, POLICY_VERSION

__all__ = ["CATALOGUE", "POLICY_VERSION"]
