"""Валидация тарифной сетки и расчёт стоимости моделей по фактическим данным."""

from __future__ import annotations

import json
from pathlib import Path

from harness.fmea.ids import FmeaId
from harness.reporting.common import MISSING, JsonObject, StatsError

# Optional cache price multipliers of a model card; estimate_cost() applies defaults when absent.
CACHE_MULTIPLIER_FIELDS = ("cache_write_multiplier", "cache_read_multiplier")


def _rate(card: object, field: str) -> float:
    """Извлечь числовую ставку из тарифной карточки модели."""
    if not isinstance(card, dict):
        return 0.0
    try:
        return float(card.get(field, 0) or 0)
    except (TypeError, ValueError):
        return 0.0


def _is_priced(card: object) -> bool:
    """Проверить, задана ли цена для модели (ненулевая ставка на вход или выход).

    Поставляемый шаблон содержит модели со ставкой 0.0 для наглядности структуры.
    Интерпретация нулевых ставок как реальных цен превратила бы незаполненный тариф в уверенный результат '0.00'.
    """
    return _rate(card, "input") > 0 or _rate(card, "output") > 0


def load_rates(path: Path | None) -> JsonObject:
    """Загрузить и провалидировать тарифную сетку из JSON-файла."""
    if path is None or not path.is_file():
        return {
            "status": MISSING,
            "reason": f"тариф не настроен: нет файла {path}",
            "models": {},
        }
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise StatsError(
            f"rate card is not readable: {path}: {exc}",
            remedy=f"fix the file-system error above for {path} and retry",
        ) from exc
    except ValueError as exc:
        raise StatsError(
            f"rate card is not valid JSON: {path}",
            fmea=FmeaId.STATS_RATE_CARD_INVALID,
        ) from exc
    if not isinstance(value, dict) or not isinstance(value.get("models"), dict):
        raise StatsError(
            f"rate card must be an object with a models object: {path}",
            fmea=FmeaId.STATS_RATE_CARD_INVALID,
        )
    for model, card in value["models"].items():
        _check_multipliers(path, model, card)
    if not any(_is_priced(card) for card in value["models"].values()):
        # An untouched template is not a rate card: every price is 0.0. Reporting its total as a
        # real 0.00 would be the tool asserting a number nobody gave it.
        return {
            "status": MISSING,
            "reason": f"тариф не заполнен — все ставки нулевые: {path}",
            "models": {},
        }
    value.setdefault("status", "ok")
    return value


def _check_multipliers(path: Path, model: object, card: object) -> None:
    """Проверить, что заданные множители кэша карточки модели являются числами."""
    if not isinstance(card, dict):
        return
    for field in CACHE_MULTIPLIER_FIELDS:
        if field not in card:
            continue
        multiplier = card[field]
        try:
            float(multiplier)
        except (TypeError, ValueError) as exc:
            raise StatsError(
                f"rate card {path}: {field} of model {model!r} is not a number: {multiplier!r}",
                fmea=FmeaId.STATS_RATE_CARD_INVALID,
            ) from exc


def _token_components(bucket: JsonObject) -> tuple[int, int, int, int]:
    """Извлечь (fresh_input, cache_write, cache_read, output) из бакета модели любого runtime."""
    if (
        "cache_creation_input_tokens" in bucket
        or "cache_read_input_tokens" in bucket
    ):
        return (
            int(bucket.get("input_tokens", 0)),
            int(bucket.get("cache_creation_input_tokens", 0)),
            int(bucket.get("cache_read_input_tokens", 0)),
            int(bucket.get("output_tokens", 0)),
        )
    cached = int(bucket.get("cached_input_tokens", 0))
    fresh = max(0, int(bucket.get("input_tokens", 0)) - cached)
    cache_write = int(bucket.get("cache_write_input_tokens", 0))
    return (fresh, cache_write, cached, int(bucket.get("output_tokens", 0)))


def estimate_cost(
    claude: JsonObject,
    codex: JsonObject,
    rates: JsonObject,
    *extra_sources: JsonObject,
) -> JsonObject:
    """Оценить стоимость использования моделей только по переданной тарифной сетке.

    В инструмент не встроены предустановленные цены. Поддерживает произвольный набор
    источников usage с сохранением обратной совместимости вызова `(claude, codex, rates)`.
    """
    if rates.get("status") != "ok":
        return {"status": MISSING, "reason": rates.get("reason", "тариф не настроен")}
    table = rates["models"]
    per_model: list[JsonObject] = []
    total = 0.0
    uncached_total = 0.0
    unpriced = []

    def price(
        model: str, fresh: int, cache_write: int, cache_read: int, output: int
    ) -> None:
        """Рассчитать стоимость токенов для конкретной модели с учётом кэша."""
        nonlocal total, uncached_total
        card = table.get(model)
        if not _is_priced(card):
            # Includes a model left at the template's 0.0: absent from the card and priced at zero
            # are the same statement — nobody said what this model costs.
            unpriced.append(model)
            return
        rate_in = _rate(card, "input") / 1_000_000
        rate_out = _rate(card, "output") / 1_000_000
        write_multiplier = float(card.get("cache_write_multiplier", 1.25))
        read_multiplier = float(card.get("cache_read_multiplier", 0.1))
        cost = (
            fresh * rate_in
            + cache_write * rate_in * write_multiplier
            + cache_read * rate_in * read_multiplier
            + output * rate_out
        )
        uncached = (fresh + cache_write + cache_read) * rate_in + output * rate_out
        total += cost
        uncached_total += uncached
        per_model.append(
            {
                "model": model,
                "cost": round(cost, 6),
                "uncached_cost": round(uncached, 6),
            }
        )

    for source in (claude, codex, *extra_sources):
        if not isinstance(source, dict) or source.get("status") != "ok":
            continue
        models = source.get("models")
        if not isinstance(models, dict):
            continue
        for model, bucket in models.items():
            if not isinstance(bucket, dict):
                continue
            fresh, cache_write, cache_read, output = _token_components(bucket)
            price(model, fresh, cache_write, cache_read, output)

    per_model.sort(key=lambda item: item["cost"], reverse=True)
    return {
        "status": "ok",
        "currency": rates.get("currency", "USD"),
        "rates_effective": rates.get("effective_date", MISSING),
        "rates_source": rates.get("source", MISSING),
        "per_model": per_model,
        "total": round(total, 6),
        "uncached_total": round(uncached_total, 6),
        "cache_saving": round(uncached_total - total, 6),
        "unpriced_models": sorted(set(unpriced)),
    }
