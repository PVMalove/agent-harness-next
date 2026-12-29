"""List the mutants of an external tool; runs in the project interpreter, not in the harness.

The adapter passes the text of this file to `python -c`, so the file imports nothing of the harness.
It reads a JSON request `{"tool", "operators", "files": {path: source}}` and writes the JSON answer
`{path: [[operator, start, end, replacement], ...]}`: each mutant is the smallest edit of its
source, in characters. Any failure of the tool ends the process with a traceback.
"""

from __future__ import annotations

import ast
import importlib
import json
import re
import sys
from collections.abc import Iterator, Sequence
from pathlib import Path

Edit = tuple[str, int, int, str]


def _edit(operator: str, offset: int, original: str, mutated: str) -> Edit:
    """The smallest replacement that turns `original`, which starts at `offset`, into `mutated`."""
    shared = min(len(original), len(mutated))
    head = 0
    while head < shared and original[head] == mutated[head]:
        head += 1
    tail = 0
    while tail < shared - head and original[-1 - tail] == mutated[-1 - tail]:
        tail += 1
    end = len(original) - tail
    return operator, offset + head, offset + end, mutated[head : len(mutated) - tail]


def _chunks(source: str) -> Iterator[tuple[int, str]]:
    """The offset and the text of each top-level statement with the lines before the next one.

    Rendering one statement per mutant instead of the whole file keeps a large file affordable.
    """
    lines = [0, *(match.end() for match in re.finditer(r"\r\n|\r|\n", source))]
    starts = [0]
    last_line = 0
    for statement in ast.parse(source).body:
        decorators = getattr(statement, "decorator_list", [])
        first = min([statement.lineno, *(item.lineno for item in decorators)])
        # A statement that shares a line with the previous one stays in its chunk.
        if last_line and first > last_line:
            starts.append(lines[first - 1])
        last_line = statement.end_lineno or first
    for start, end in zip(starts, [*starts[1:], len(source)]):
        yield start, source[start:end]


def _cosmic_ray(source: str, operators: Sequence[str]) -> Iterator[Edit]:
    tree = importlib.import_module("cosmic_ray.ast")
    mutating = importlib.import_module("cosmic_ray.mutating")
    plugins = importlib.import_module("cosmic_ray.plugins")
    known = [(name, plugins.get_operator(name)()) for name in operators]
    for offset, chunk in _chunks(source):
        nodes = list(tree.ast_nodes(tree.get_ast(chunk)))
        for name, operator in known:
            count = sum(len(list(operator.mutation_positions(node))) for node in nodes)
            for occurrence in range(count):
                mutated = mutating.MutationVisitor.mutate_code(chunk, operator, occurrence)
                if mutated is None:
                    raise RuntimeError(f"{name} did not apply its occurrence {occurrence}")
                if mutated != chunk:
                    yield _edit(name, offset, chunk, mutated)


TOOLS = {"cosmic-ray": _cosmic_ray}


def main(request_path: str, answer_path: str) -> None:
    request = json.loads(Path(request_path).read_text(encoding="utf-8"))
    find = TOOLS[request["tool"]]
    answer = {
        path: list(find(source, request["operators"])) for path, source in request["files"].items()
    }
    Path(answer_path).write_text(json.dumps(answer), encoding="utf-8")


if __name__ == "__main__":
    main(*sys.argv[1:])
