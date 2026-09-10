from __future__ import annotations

import random
from dataclasses import dataclass


@dataclass(frozen=True)
class Challenge:
    question: str
    options: tuple[str, ...]
    answer: int


def _shuffled(rnd: random.Random, correct: str, wrong: list[str]) -> tuple[tuple[str, ...], int]:
    options = [correct, *wrong]
    rnd.shuffle(options)
    return tuple(options), options.index(correct)


def _arithmetic(rnd: random.Random) -> Challenge:
    a, b = rnd.randint(2, 19), rnd.randint(2, 19)
    if rnd.random() < 0.5:
        correct, question = a + b, f"Сколько будет {a} + {b}?"
    else:
        a, b = max(a, b), min(a, b)
        correct, question = a - b, f"Сколько будет {a} − {b}?"

    wrong: set[int] = set()
    while len(wrong) < 4:
        candidate = correct + rnd.choice([-9, -7, -5, -3, -2, -1, 1, 2, 3, 5, 7, 9])
        if candidate != correct and candidate >= 0:
            wrong.add(candidate)

    options, answer = _shuffled(rnd, str(correct), [str(value) for value in wrong])
    return Challenge(question=question, options=options, answer=answer)


_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("фрукт", ("яблоко", "груша", "слива", "апельсин", "виноград", "персик")),
    ("животное", ("кошка", "собака", "лошадь", "барсук", "олень", "выдра")),
    ("цвет", ("красный", "зелёный", "синий", "жёлтый", "фиолетовый", "оранжевый")),
    ("город", ("Казань", "Самара", "Томск", "Псков", "Омск", "Тверь")),
    ("металл", ("медь", "олово", "железо", "свинец", "цинк", "никель")),
    ("инструмент", ("молоток", "отвёртка", "пила", "рубанок", "стамеска", "плоскогубцы")),
)


def _category(rnd: random.Random) -> Challenge:
    (target_name, target_items), (_, other_items) = rnd.sample(_GROUPS, 2)
    correct = rnd.choice(target_items)
    wrong = rnd.sample(other_items, 4)
    options, answer = _shuffled(rnd, correct, list(wrong))
    return Challenge(question=f"Выберите {target_name}", options=options, answer=answer)


def _counting(rnd: random.Random) -> Challenge:
    symbol = rnd.choice("★●▲■◆")
    count = rnd.randint(3, 9)
    wrong = rnd.sample([n for n in range(2, 12) if n != count], 4)
    options, answer = _shuffled(rnd, str(count), [str(value) for value in wrong])
    return Challenge(
        question=f"Сколько знаков в строке: {symbol * count}",
        options=options,
        answer=answer,
    )


_BUILDERS = (_arithmetic, _category, _counting)


def generate(rnd: random.Random | None = None) -> Challenge:
    rnd = rnd or random.Random()
    return rnd.choice(_BUILDERS)(rnd)
