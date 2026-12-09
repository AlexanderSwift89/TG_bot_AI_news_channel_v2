"""Every prompt the generator sends, byte for byte, on fixed inputs.

The safety net of the prompt catalogue (`openspec/changes/prompt-catalogue-v1`,
step DS-0.7a; Stage 1.1 queue item 5.10, R-50). The prompts are about to move
out of `app/content_generation.py` and `app/editorial_review.py` into
`app/prompts/`, and the move must not change one byte of what a model receives.
This test was written against the code before the move and is not edited by it.

A trail is the prompt log of one pipeline, call by call (`tests/_prompt_trail.py`
drives the product's generator with a scripted model). Five pipelines between
them reach every prompt the generator has: the post's day, a desk review with
moderator notes, the Sunday digest, the channel versions and the offline
profile. The snapshots are `tests/snapshots/prompts/<fixture>_<scenario>.txt`;
a mismatch names the call that changed and its first differing line.

A deliberate prompt change re-records the trails, in its own commit:
`PROMPT_SNAPSHOTS=record pytest tests/test_prompt_snapshots.py`, then read the
diff -- it is the change every model will see.
"""

from __future__ import annotations

import os

import pytest

from tests._prompt_trail import (
    AI_FIXTURE,
    RECORD_SWITCH,
    SCENARIOS,
    SNAPSHOT_DIR,
    first_difference,
    render_trail,
    run_trail,
)

# What the five trails must reach between them: every kind of call that
# carries a prompt, with the provider that answers it. A scripted answer that
# ended a loop early would drop a prompt from the snapshot without a word;
# this list is what makes that loud.
EXPECTED_CALLS = {
    ("topic_selection", "deepseek"),
    ("topic_selection", "local_keywords"),
    ("post_knowledge", "deepseek"),
    ("post_dossier", "deepseek"),
    ("post_summary", "deepseek"),
    ("post_summary", "local"),
    ("post_summary", "local_empty"),
    ("editorial_review", "deepseek"),
    ("editorial_fact_check", "deepseek"),
    ("editorial_revision", "deepseek"),
    ("moderator_revision", "deepseek"),
    ("weekly_digest", "deepseek"),
    ("weekly_digest", "local"),
    ("post_translation", "deepseek"),
    ("post_translation", "local"),
    ("digest_translation", "deepseek"),
    ("source_titles_translation", "deepseek"),
    ("source_titles_translation", "local"),
    ("surface_adapt_max", "deepseek"),
    ("surface_adapt_dzen", "deepseek"),
    ("messenger_editorial_review", "deepseek"),
    ("messenger_editorial_fact_check", "deepseek"),
    ("messenger_editorial_revision", "deepseek"),
    ("image_prompt", "deepseek"),
    ("image_generation", "yandexart"),
    ("image_generation", "local"),
}


def assert_trail(name: str, logs: list[dict[str, str]]) -> None:
    """Compare a trail with its snapshot, or write it under the record switch.

    Read as bytes and decoded: no newline translation stands between the
    snapshot and the comparison. A checkout that turned the file's line ends
    into CRLF is read back as LF; a carriage return inside a prompt is refused
    on its own, so the two cannot hide each other.
    """

    actual = render_trail(logs, title=f"prompt trail {name}: tests/test_prompt_snapshots.py")
    assert "\r" not in actual, f"prompt trail {name}: a prompt carries a carriage return"
    path = SNAPSHOT_DIR / f"{name}.txt"
    if os.environ.get(RECORD_SWITCH) == "record":
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(actual.encode("utf-8"))
        pytest.skip(f"recorded {path.name}")
    assert path.exists(), f"no snapshot {path.name}: record it with {RECORD_SWITCH}=record"
    expected = path.read_bytes().decode("utf-8").replace("\r\n", "\n")
    if actual != expected:
        pytest.fail(first_difference(name, expected, actual))


@pytest.mark.parametrize("scenario", sorted(SCENARIOS))
def test_the_prompts_of_a_pipeline_are_the_recorded_ones(scenario: str) -> None:
    assert_trail(f"{AI_FIXTURE.name}_{scenario}", run_trail(scenario, AI_FIXTURE))


def test_the_trails_reach_every_prompt() -> None:
    reached = {
        (entry["kind"], entry["provider"])
        for scenario in SCENARIOS
        for entry in run_trail(scenario, AI_FIXTURE)
    }
    assert reached == EXPECTED_CALLS


def test_a_trail_is_the_same_twice() -> None:
    """Nothing in a prompt depends on the clock, a random id or a previous run."""

    first = render_trail(run_trail("post_day", AI_FIXTURE), title="first")
    second = render_trail(run_trail("post_day", AI_FIXTURE), title="first")
    assert first == second
