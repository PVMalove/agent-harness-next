"""Сериализация Repo Map и отбор файлов в бюджет токенов.

Карта сериализуется в канонический JSON, а `estimated_tokens` учитывает само это поле. Отбор идёт по
ранжированному списку: файл входит в карту, если карта с ним укладывается в бюджет, иначе
пропускается, и проверяются следующие. Размер кандидата считается приращением длины JSON, а не новой
сериализацией всей карты, поэтому отбор линеен по числу файлов, рёбер и диагностик.

Пропущенные файлы с причиной перечислены в `omitted`: `unreachable` — без пути от seeds, `budget` —
не поместились в бюджет. `omitted` — диагностика отбора, а не часть карты для чтения: оно не входит
в `estimated_tokens`, иначе список путей карты задачи большого репозитория сам превысил бы бюджет.
"""

from __future__ import annotations

import json
from collections.abc import Collection, Mapping, Sequence

from harness.repo_map.graph import Diagnostic, EdgeRecord
from harness.token_estimator import estimate_tokens_for_counts, utf8_byte_counts

# `_sized` stops after this many passes: the digit width of the estimate settles in at most a few.
MAX_SIZE_ITERATIONS = 8


def encode(payload: Mapping[str, object]) -> str:
    """Сериализовать карту в канонический JSON: сортировка ключей, без пробелов, перевод строки в конце."""
    return (
        json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        + "\n"
    )


def _item_bytes(item: object) -> tuple[int, int]:
    """Число ASCII- и не-ASCII-байтов канонического JSON одного элемента списка в UTF-8."""
    return utf8_byte_counts(
        json.dumps(
            item, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
    )


def _payload_bytes(payload: Mapping[str, object]) -> tuple[int, int]:
    """Число ASCII- и не-ASCII-байтов канонического JSON карты без цифры `0` поля `estimated_tokens`."""
    ascii_bytes, non_ascii_bytes = utf8_byte_counts(encode(payload).encode("utf-8"))
    return ascii_bytes - len("0"), non_ascii_bytes


def converged_estimate_for_counts(ascii_bytes: int, non_ascii_bytes: int) -> int:
    """Оценка токенов карты, в которой без числа `estimated_tokens` заданы ASCII- и не-ASCII-байты.

    Цифры числа — ASCII-байты, и само число входит в длину, поэтому оценка повторяется, пока ширина
    числа не стабилизируется; если за `MAX_SIZE_ITERATIONS` итераций сходимости нет, поднимается
    `ValueError`.
    """
    size = 0
    for _ in range(MAX_SIZE_ITERATIONS):
        next_size = estimate_tokens_for_counts(
            ascii_bytes + len(str(size)), non_ascii_bytes
        )
        if next_size == size:
            return size
        size = next_size
    raise ValueError("token estimate did not converge")


def converged_estimate(byte_count_without_estimate: int) -> int:
    """Оценка токенов карты, у которой известна только длина без числа `estimated_tokens`.

    Без содержимого все байты считаются не-ASCII, как в `estimate_tokens_for_bytes`.
    """
    return converged_estimate_for_counts(0, byte_count_without_estimate)


def sized(payload: dict[str, object]) -> tuple[str, int]:
    """Сериализовать карту с вычисленным `estimated_tokens`, учитывающим само это поле."""
    payload["estimated_tokens"] = 0
    size = converged_estimate_for_counts(*_payload_bytes(payload))
    payload["estimated_tokens"] = size
    return encode(payload), size


class _ListBytes:
    """Байты JSON-массива, к которому добавляются элементы: `[]`, элементы и запятые между ними.

    Скобки и запятые — ASCII, поэтому не-ASCII-байты дают только сами элементы.
    """

    def __init__(self) -> None:
        """Начать с пустого массива."""
        self.items = 0
        self.ascii_bytes = 0
        self.non_ascii_bytes = 0

    def extra_with(self, count: int, item_bytes: tuple[int, int]) -> tuple[int, int]:
        """ASCII- и не-ASCII-байты сверх `[]`, если добавить `count` элементов с байтами `item_bytes`."""
        total = self.items + count
        return (
            self.ascii_bytes + item_bytes[0] + max(total - 1, 0),
            self.non_ascii_bytes + item_bytes[1],
        )

    def add(self, count: int, item_bytes: tuple[int, int]) -> None:
        """Зафиксировать добавление элементов."""
        self.items += count
        self.ascii_bytes += item_bytes[0]
        self.non_ascii_bytes += item_bytes[1]


def _sum_bytes(counts: Sequence[tuple[int, int]]) -> tuple[int, int]:
    """Сложить пары ASCII- и не-ASCII-байтов."""
    return sum(item[0] for item in counts), sum(item[1] for item in counts)


def select_within_budget(
    payload: dict[str, object],
    ordered: Sequence[str],
    files: Mapping[str, Mapping[str, object]],
    edges: Sequence[EdgeRecord],
    diagnostics: Sequence[Diagnostic],
    max_tokens: int,
    *,
    unreachable: Collection[str] = frozenset(),
) -> str:
    """Отобрать файлы по порядку `ordered`, пока карта укладывается в `max_tokens`, и сериализовать её.

    В карту попадают рёбра только между выбранными файлами и диагностика только выбранных файлов.
    `payload` должен содержать пустые `files`, `edges` и `diagnostics`; он дополняется результатом.
    Файл из `unreachable` (недостижим от seeds) в карту не отбирается и получает в `omitted`
    причину `unreachable`; файл, не уместившийся в бюджет, — причину `budget`.
    """
    unreachable_set = frozenset(unreachable)
    payload["files"], payload["edges"], payload["diagnostics"] = [], [], []
    payload["estimated_tokens"] = 0
    base_ascii, base_non_ascii = _payload_bytes(payload)
    edge_bytes = [_item_bytes(edge) for edge in edges]
    incident: dict[str, list[int]] = {path: [] for path in files}
    for index, edge in enumerate(edges):
        incident[edge["source"]].append(index)
        if edge["target"] != edge["source"]:
            incident[edge["target"]].append(index)
    diagnostic_bytes: dict[str, list[tuple[int, int]]] = {}
    for diagnostic in diagnostics:
        diagnostic_bytes.setdefault(diagnostic["path"], []).append(
            _item_bytes(diagnostic)
        )
    lists = {"files": _ListBytes(), "edges": _ListBytes(), "diagnostics": _ListBytes()}
    selected: set[str] = set()
    for path in ordered:
        if path in unreachable_set:
            continue
        new_edges = [
            index
            for index in incident[path]
            if {edges[index]["source"], edges[index]["target"]} <= selected | {path}
        ]
        additions = {
            "files": (1, _item_bytes(files[path])),
            "edges": (
                len(new_edges),
                _sum_bytes([edge_bytes[index] for index in new_edges]),
            ),
            "diagnostics": (
                len(diagnostic_bytes.get(path, [])),
                _sum_bytes(diagnostic_bytes.get(path, [])),
            ),
        }
        extra = _sum_bytes(
            [
                lists[name].extra_with(count, size)
                for name, (count, size) in additions.items()
            ]
        )
        if (
            converged_estimate_for_counts(
                base_ascii + extra[0], base_non_ascii + extra[1]
            )
            <= max_tokens
        ):
            selected.add(path)
            for name, (count, size) in additions.items():
                lists[name].add(count, size)
    payload["files"] = [files[path] for path in ordered if path in selected]
    payload["edges"] = [
        edge
        for edge in edges
        if edge["source"] in selected and edge["target"] in selected
    ]
    payload["diagnostics"] = [
        diagnostic for diagnostic in diagnostics if diagnostic["path"] in selected
    ]
    sized(payload)
    omitted = sorted(set(ordered) - selected)
    payload["omitted"] = {
        "budget": [path for path in omitted if path not in unreachable_set],
        "unreachable": [path for path in omitted if path in unreachable_set],
    }
    return encode(payload)
