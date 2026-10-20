"""Quality lab: measure what the generated articles actually look like.

The article-quality work of 2026-10-19 shipped a chain of agents, a length
range and a knowledge sheet, and the owner still saw articles no better than
before. Nobody could say by how much, because nothing measured them. This
package is the measurement (`docs/quality_lab.md`):

- `measure.py` -- the deterministic metrics of one post, pure: the headline,
  the conclusion, the length and its trim, the version the loop published,
  the knowledge sheet, the answers the parsers could not read, the blocks that
  retell one source, the spend;
- `report.py` -- those metrics over a read-only copy of the production
  database: the baseline before a fix, the check after it;
- `cases.py`, `build_cases.py`, `run.py`, `judge.py`, `costs.py` -- the stand: a golden
  set of real news days, the real `generate_post` over it with a recorded
  transport and a cost limit, and a blind pairwise judge.

Like `scripts.discovery_lab`, a regular package in the `scripts/` namespace,
run from the repository root as `python -m scripts.quality_lab.<module>`: `-m`
puts the working tree first on `sys.path` and shadows the stale copy of `app`
in the user site-packages. The product code never imports the lab.
"""

from __future__ import annotations

from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
REPO_ROOT = PACKAGE_DIR.parents[1]

# `data/` is git-ignored: reports, recordings, cases and generated texts stay
# local -- feed excerpts and model answers never reach git.
DEFAULT_DATA_ROOT = REPO_ROOT / "data" / "quality_lab"
CASES_DIR = DEFAULT_DATA_ROOT / "cases"
RECORDINGS_DIR = DEFAULT_DATA_ROOT / "recordings"
RUNS_DIR = DEFAULT_DATA_ROOT / "runs"
JOURNAL_PATH = DEFAULT_DATA_ROOT / "costs.jsonl"
