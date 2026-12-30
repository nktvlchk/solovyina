"""What the model calls cost: tokens are counted by the provider, priced here.

The prices are of 24.12.2026, dollars per million tokens (input, output), from
platform.claude.com/docs/en/about-claude/pricing (that of Opus is of 30.12.2026);
those of the open models are of 29.12.2026, from the catalogue of Nebius Token
Factory. A model that is not on the list is counted without a price, never with a guess.
"""

from __future__ import annotations

from collections.abc import Iterable

PRICES = {
    "claude-haiku-4-5": (1.0, 5.0),
    "claude-haiku-5-5": (0.1, 0.5),
    "claude-sonnet-5-5": (2.0, 10.0),
    "claude-sonnet-5-6": (2.0, 10.0),
    "claude-opus-5-6": (4.0, 20.0),
    "deepseek-ai/DeepSeek-V4.1-Flash-1017-fast": (0.6, 2.4),  # before the one whose name it begins with
    "deepseek-ai/DeepSeek-V4.1-Flash-1017": (0.3, 1.2),
    "zai-org/GLM-5.3-Flash": (0.15, 0.5),
}
PREFIX = "tokens."
KINDS = {
    "translate": "переклад",
    "word": "короткі слова",
    "check": "перевірка тексту",
    "explain": "Поясни слово",
    "photo": "фото",
    "letter": "письмо B2",
    "speaking": "говоріння B2",
    "lesson": "матеріали уроків",
    "compare": "порівняння моделей",
}


def cost(model: str, tokens_in: int, tokens_out: int) -> float | None:
    for name, (price_in, price_out) in PRICES.items():
        if model.startswith(name):
            return (tokens_in * price_in + tokens_out * price_out) / 1_000_000
    return None


def counter(metrics):
    """For the provider: adds up the tokens of every answer by day, kind and model."""

    def count(kind: str, model: str, tokens_in: int, tokens_out: int) -> None:
        metrics.incr(f"{PREFIX}in:{kind}:{model}", tokens_in)
        metrics.incr(f"{PREFIX}out:{kind}:{model}", tokens_out)

    return count


def dollars(amount: float) -> str:
    return f"${amount:.2f}" if amount >= 0.1 else f"${amount:.3f}"


def report(rows: Iterable[dict]) -> list[str]:
    """Lines for /stats out of MetricsRepository.summary()."""
    used: dict[tuple[str, str], list[int]] = {}
    for row in rows:
        if not row["name"].startswith(PREFIX):
            continue
        way, kind, model = row["name"].removeprefix(PREFIX).split(":", 2)
        entry = used.setdefault((kind, model), [0, 0, 0])
        entry[0 if way == "in" else 1] += row["total_ms"]
        entry[2] = max(entry[2], row["count"])
    priced, unknown = [], []
    for (kind, model), (tokens_in, tokens_out, calls) in used.items():
        amount = cost(model, tokens_in, tokens_out)
        name = f"{KINDS.get(kind, kind)} · {model}: {calls}"
        if amount is None:
            unknown.append(f"• {name}, ціна невідома, токенів {tokens_in + tokens_out}")
        else:
            priced.append((amount, f"• {name}, {dollars(amount)}"))
    if not used:
        return []
    priced.sort(key=lambda item: -item[0])
    total = sum(amount for amount, _ in priced)
    return [f"💵 <b>Моделі Claude:</b> {dollars(total)}", *(line for _, line in priced), *unknown]
