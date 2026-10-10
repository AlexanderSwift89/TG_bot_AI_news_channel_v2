"""Versioned prompts of role 6 (L1-L5): topic brief, query plan, relevance, rerank, judge, policy.

Empty: experiments belong to the search optimization stage (decision Р-Д9).
One file per prompt version, `<task>.v<N>.txt`, never edited
after the first recorded answer: a recorded answer is found by the hash of the
exact prompt (`model_answers.prompt_sha256`), so a changed prompt is a new
version with new recordings, and the old replays stay reproducible.
"""
