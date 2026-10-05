"""Ranking experiments of role 5 (S10-S15): embeddings, near-duplicates, stories, formula, rerank, MMR.

Empty: experiments belong to the search optimization stage (decision Р-Д9).
Code here works on recorded inputs only (`replay.load_day_inputs`)
and reaches a paid embedding or model only through the recorder, so that the
budget guard and the cost journal see it; a component a candidate uses is called
from that candidate's pipeline in `pipelines/`.
"""
