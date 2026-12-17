"""Отчёт по запросам к ИИ из таблицы ai_requests (задача #24).

    python -m app.ai_report                       # последние 7 дней
    python -m app.ai_report --days 1
    python -m app.ai_report --price claude-haiku-5-5=0.1:0.5 --price claude-sonnet-5-5=2:10

В Docker: docker compose exec app python -m app.ai_report

По каждому агенту и модели: число запросов, среднее и p95 время ответа, токены, доля неразобранных ответов
и повторов. Строки, где нарушены нефункциональные требования (время ответа или неразобранных ≥ 2%),
помечены «!». --price model=вход:выход — цена в $ за миллион токенов; с ней в отчёте появляется стоимость.
"""

import argparse
from dataclasses import dataclass

from sqlalchemy import Engine, create_engine, text

from app.config import get_settings

# p95 времени ответа из нефункциональных требований (отчёт, таблица 2), в секундах
LATENCY_LIMIT_S = {"strategist": 30, "planner": 60, "decomposer": 10, "profiler": 10}
BAD_JSON_LIMIT = 0.02

QUERY = text(
    """
    SELECT agent::text, model, count(*) AS n,
           avg(latency_ms) AS avg_ms,
           percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms) AS p95_ms,
           sum(input_tokens) AS tokens_in, sum(output_tokens) AS tokens_out,
           avg((NOT parsed_ok)::int) AS bad_share, avg(retried::int) AS retry_share
    FROM ai_requests
    WHERE created_at >= now() - make_interval(days => :days)
    GROUP BY agent, model
    ORDER BY agent, model
    """
)


@dataclass
class Row:
    agent: str
    model: str
    n: int
    avg_s: float
    p95_s: float
    tokens_in: int
    tokens_out: int
    bad_share: float
    retry_share: float
    cost_usd: float | None = None

    @property
    def problems(self) -> list[str]:
        out = []
        limit = LATENCY_LIMIT_S.get(self.agent)
        if limit is not None and self.p95_s > limit:
            out.append(f"p95 {self.p95_s:.1f} с > {limit} с")
        if self.bad_share >= BAD_JSON_LIMIT:
            out.append(f"неразобранных {self.bad_share:.0%} ≥ {BAD_JSON_LIMIT:.0%}")
        return out


def parse_prices(items: list[str]) -> dict[str, tuple[float, float]]:
    prices = {}
    for item in items:
        model, _, pair = item.partition("=")
        price_in, _, price_out = pair.partition(":")
        prices[model] = (float(price_in), float(price_out))
    return prices


def collect(engine: Engine, days: int = 7, prices: dict[str, tuple[float, float]] | None = None) -> list[Row]:
    prices = prices or {}
    with engine.connect() as c:
        raw = c.execute(QUERY, {"days": days}).mappings().all()
    rows = []
    for r in raw:
        row = Row(
            agent=r["agent"],
            model=r["model"],
            n=r["n"],
            avg_s=float(r["avg_ms"]) / 1000,
            p95_s=float(r["p95_ms"]) / 1000,
            tokens_in=int(r["tokens_in"]),
            tokens_out=int(r["tokens_out"]),
            bad_share=float(r["bad_share"]),
            retry_share=float(r["retry_share"]),
        )
        if row.model in prices:
            p_in, p_out = prices[row.model]
            row.cost_usd = (row.tokens_in * p_in + row.tokens_out * p_out) / 1_000_000
        rows.append(row)
    return rows


def render(rows: list[Row], days: int) -> str:
    if not rows:
        return f"За {days} дн. запросов к ИИ не было."
    with_cost = any(r.cost_usd is not None for r in rows)
    head = ["агент", "модель", "запросов", "сред, с", "p95, с", "токены вх/вых", "неразобр.", "повторы"]
    if with_cost:
        head.append("$")
    lines = [head]
    for r in rows:
        line = [
            ("! " if r.problems else "") + r.agent,
            r.model,
            str(r.n),
            f"{r.avg_s:.1f}",
            f"{r.p95_s:.1f}",
            f"{r.tokens_in}/{r.tokens_out}",
            f"{r.bad_share:.0%}",
            f"{r.retry_share:.0%}",
        ]
        if with_cost:
            line.append("—" if r.cost_usd is None else f"{r.cost_usd:.4f}")
        lines.append(line)
    widths = [max(len(line[i]) for line in lines) for i in range(len(head))]
    out = [f"Запросы к ИИ за {days} дн.", ""]
    out += ["  ".join(cell.ljust(w) for cell, w in zip(line, widths, strict=True)).rstrip() for line in lines]
    total = sum(r.n for r in rows)
    bad = sum(r.bad_share * r.n for r in rows) / total
    out += ["", f"Всего запросов: {total}, неразобранных ответов: {bad:.1%}"]
    if with_cost:
        out.append(f"Стоимость по указанным ценам: ${sum(r.cost_usd or 0 for r in rows):.4f}")
    problems = [f"{r.agent} / {r.model}: {', '.join(r.problems)}" for r in rows if r.problems]
    if problems:
        out += ["", "Нарушены требования:"] + [f"  ! {p}" for p in problems]
    return "\n".join(out)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Отчёт по запросам к ИИ (ai_requests)")
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--price", action="append", default=[], metavar="MODEL=IN:OUT", help="$ за 1 млн токенов")
    args = ap.parse_args(argv)
    engine = create_engine(get_settings().database_url)
    print(render(collect(engine, args.days, parse_prices(args.price)), args.days))


if __name__ == "__main__":
    main()
