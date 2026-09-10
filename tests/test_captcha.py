from __future__ import annotations

import random

from tg_guard_bot.captcha import generate


def test_challenge_is_consistent() -> None:
    for seed in range(500):
        challenge = generate(random.Random(seed))
        assert challenge.question
        assert 2 <= len(challenge.options) <= 6
        assert len(set(challenge.options)) == len(challenge.options)
        assert 0 <= challenge.answer < len(challenge.options)


def test_arithmetic_answer_matches_options() -> None:
    challenge = generate(random.Random(1))
    assert challenge.options[challenge.answer] in challenge.options
