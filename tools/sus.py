"""Подсчёт SUS для юзабилити-теста (docs/usability-test.md).

Вход: CSV, по строке на участника, 10 ответов от 1 до 5 через запятую (первая колонка может быть меткой У1…).
Запуск: python tools/sus.py ответы.csv
"""

import csv
import statistics
import sys


def sus(answers: list[int]) -> float:
    if len(answers) != 10 or any(not 1 <= a <= 5 for a in answers):
        raise ValueError(f"нужно 10 ответов от 1 до 5, получено: {answers}")
    total = sum((a - 1) if i % 2 == 0 else (5 - a) for i, a in enumerate(answers))
    return total * 2.5


def main(path: str) -> None:
    scores = []
    with open(path, encoding="utf-8") as f:
        for row in csv.reader(f):
            cells = [c.strip() for c in row if c.strip()]
            if not cells:
                continue
            label = cells[0] if not cells[0].isdigit() else f"У{len(scores) + 1}"
            nums = [int(c) for c in cells if c.isdigit()]
            score = sus(nums)
            scores.append(score)
            print(f"{label}: {score:.1f}")
    if scores:
        spread = f", от {min(scores):.1f} до {max(scores):.1f}" if len(scores) > 1 else ""
        print(f"SUS: среднее {statistics.mean(scores):.1f} по {len(scores)} участникам{spread}")


if __name__ == "__main__":
    main(sys.argv[1])
