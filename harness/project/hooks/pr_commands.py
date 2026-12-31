#!/usr/bin/env python3
"""Разбор Bash-команды PreToolUse-хуков: merge-блок и ветка создаваемого PR/MR.

Правило `check` запрещает команду, которая запускает merge PR/MR: `gh pr merge`,
`glab mr merge|accept` или вызов API (`merge_blocked`). Текст о merge в аргументах, сообщениях и
heredoc командой не считается; команду, которую разбор не понял, hook пропускает: последнее слово за
правилами веток на сервере.
`qa_gate_state.py` импортирует модуль, чтобы найти ветку создаваемого PR/MR (`create_heads`),
`public_attribution.py` — чтобы найти публикации (`forge_call`).
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Iterator, NamedTuple

if TYPE_CHECKING:
    from harness.project.hooks.adapters.base import Event
    from harness.project.hooks.command_options import Args, options
    from harness.project.hooks.guard_rules import Finding
    from harness.project.hooks.shell_parser import (
        MODULE_COMPLETE as _PARSER_COMPLETE,
        parse,
        positions,
        program,
        solid,
    )
else:
    from command_options import Args, options
    from guard_rules import Finding  # sibling in the installed hooks directory
    from shell_parser import (
        MODULE_COMPLETE as _PARSER_COMPLETE,
        parse,
        positions,
        program,
        solid,
    )

assert _PARSER_COMPLETE

MERGE_REFUSAL = (
    "Zero Auto-Merge: 'gh pr merge', 'glab mr merge'/'accept' и слияние через API (gh api, glab api, "
    "curl) запрещены агенту — мердж в основную ветку выполняет только разработчик вручную "
    "(.harness/instructions/git-workflow.md)."
)
# The same merge through the API: the endpoint of a PR/MR or of a branch merge, and the mutations.
API_CLIENTS = frozenset({"curl", "gh", "glab", "wget"})
API_ENDPOINT_TEXT = (
    r"(?:/(?:pulls|merge_requests)/[^/\s?]+/merge|\brepos/[^/\s]+/[^/\s]+/merges)\b"
)
API_MUTATION_TEXT = (
    r"\b(?:mergePullRequest|enablePullRequestAutoMerge|enqueuePullRequest|mergeBranch"
    r"|mergeRequestAccept)\b"
)
API_MERGE_PATH = re.compile(rf"\S*{API_ENDPOINT_TEXT}/?(?:[?#]\S*)?")
API_MERGE_MUTATION = re.compile(API_MUTATION_TEXT)
API_METHOD = re.compile(r"(?:-[A-Za-z]*X|--method|--request)(?:=?(?P<value>.*))")
# Запись прямо в ветку на сервере: файл, коммит, перенос или удаление ветки.
API_BRANCH = re.compile(
    r"\S*?(?:^|/)?(?:repos/[^/\s]+/[^/\s]+/(?:git/refs/heads/(?P<ref>[^?\s]+)|contents/\S*)"
    r"|projects/[^/\s]+/repository/(?:branches/(?P<branch>[^?/\s]+)|commits|files/\S*))/?(?:\?\S*)?"
)
API_REFS = re.compile(r"\b(?:createCommitOnBranch|deleteRef|updateRefs?)\b")
NAMED_BRANCH = re.compile(
    r"(?:\bbranch(?:Name)?\"?\s*[:=]\s*\"?|refs/heads/)([^\"\s,&}]+)"
)
# A request body: without an explicit method the clients then send a POST. `-f` is a field for
# `gh` and `glab`, and `--fail` for `curl`.
FIELD_BODY = r"(?:-[fF]|--(?:raw-)?field|--input).*"
CURL_BODY = r"(?:-[fgikLnNsSv0-9]*[dFT]|--(?:data|json|form|upload-file)).*"
WGET_BODY = r"--(?:post|body)-(?:data|file).*"
API_BODY = {
    "curl": re.compile(CURL_BODY),
    "gh": re.compile(FIELD_BODY),
    "glab": re.compile(FIELD_BODY),
    "wget": re.compile(WGET_BODY),
}
# `glab api` creates a merge request by a POST to `projects/<id>/merge_requests` (#1266): an
# explicit POST method, or a field without another method (glab then defaults to POST).
API_CREATE_TEXT = (
    r"\bglab\s+api\b(?=[^\n]*?/merge_requests(?![/\w-]))"
    r"(?![^\n]*?(?:\s-X\s*|--method[=\s]+)(?i:get|put|patch|delete|head)\b)"
    r"(?=[^\n]*?(?:\s-X\s*(?i:post)\b|--method[=\s]+(?i:post)\b"
    r"|\s(?:-[fF]|--field|--raw-field)[\s=]))"
)
API_CREATE = re.compile(API_CREATE_TEXT)
# Опции `gh pr create` и `glab mr create`, после которых стоит значение.
REPOSITORY = "-R --repo"
GH_VALUES = options(
    f"{REPOSITORY} -a -B -b -F -H -l -m -p -r -T -t --assignee --base --body --body-file --head --label"
    " --milestone --project --recover --reviewer --template --title"
)
GLAB_VALUES = options(
    f"{REPOSITORY} -a -b -d -H -i -l -m -s -t --assignee --description --description-file --head"
    " --label --milestone --related-issue --reviewer --source-branch --target-branch --title"
)
CREATES = {
    "gh": (("pr create", "pr new"), GH_VALUES),
    "glab": (("mr create", "mr new"), GLAB_VALUES),
}
API_FIELDS = options("-f -F --field --raw-field")


def _branches(client: str, args: list[str]) -> list[str]:
    """Ветки, которые вызов API меняет на сервере; "" — ветка по умолчанию."""
    text = "\n".join(args)
    named = NAMED_BRANCH.findall(text)
    if any(arg.rstrip("/").endswith("graphql") for arg in args):
        return (named or [""]) if API_REFS.search(text) else []
    path = next(filter(None, map(API_BRANCH.fullmatch, args)), None)
    if path is None or reads_only(args, client):
        return []
    if found := path["ref"] or path["branch"]:
        return [found]
    # Что лежит в теле из файла, неизвестно.
    unread = any(re.search(r"^--input|^@|^-d@", arg) for arg in args)
    return named or ([] if unread else [""])


def branches_written(command: str) -> list[str]:
    """Ветки на сервере, в которые команда пишет через API: `gh api`, `glab api`, `curl`."""
    return [
        branch
        for argv in parse(command).commands
        for start in positions(argv)
        if program(argv[start]) in API_CLIENTS
        for branch in _branches(
            program(argv[start]), list(map(solid, argv[start + 1 :]))
        )
    ]


class ForgeCall(NamedTuple):
    """Вызов `gh` или `glab`: группа и действие (`pr create`) и слова после них."""

    name: str
    verbs: str
    words: list[str]


def reads_only(args: list[str], client: str) -> bool:
    """Только ли читает вызов API: метод `GET`/`HEAD` или ни метода, ни тела запроса."""
    methods = []
    for index, arg in enumerate(args):
        found = API_METHOD.fullmatch(arg)
        if found:
            following = args[index + 1] if index + 1 < len(args) else ""
            methods.append(found["value"] or following)
    if not methods:
        return not any(map(API_BODY[client].fullmatch, args))
    return all(method.upper() in ("GET", "HEAD") for method in methods)


def _api_merge(client: str, args: list[str]) -> bool:
    """Сливает ли вызов API PR/MR или ветку: `PUT …/pulls/5/merge`, `…/merges`, GraphQL-мутация.
    Чтение `GET …/pulls/5/merge` (слит ли PR) слиянием не считается."""
    if any(arg.rstrip("/").endswith("graphql") for arg in args) and any(
        map(API_MERGE_MUTATION.search, args)
    ):
        return True
    return any(map(API_MERGE_PATH.fullmatch, args)) and not reads_only(args, client)


def forge_call(argv: list[str], start: int) -> ForgeCall:
    """Вызов `gh`/`glab`, программа которого стоит в `argv[start]`.

    Опция репозитория может стоять где угодно: `gh -R o/r pr create`, `gh pr -R o/r create`."""
    verbs: list[str] = []
    rest: list[str] = []
    words = iter(argv[start + 1 :])
    for word in words:
        if len(verbs) == 2 or verbs == ["api"]:
            rest.append(word)
        elif word in ("-R", "--repo", "--hostname"):
            rest += [word, next(words, "")]
        elif word.startswith("-"):
            rest.append(word)
        else:
            verbs.append(word)
    return ForgeCall(program(argv[start]), " ".join(verbs), rest)


def forge_calls(command: str) -> Iterator[ForgeCall]:
    """Все вызовы `gh` и `glab`, которые выполнит команда."""
    for argv in parse(command).commands:
        for start in positions(argv):
            if program(argv[start]) in CREATES:
                yield forge_call(argv, start)


def merge_blocked(command: str) -> bool:
    """Запускает ли команда merge PR/MR: `gh pr merge`, `glab mr merge|accept` или вызов API."""
    for call in forge_calls(command):
        merges = call.name == "gh" and call.verbs == "pr merge"
        merges = (
            merges or call.name == "glab" and call.verbs in ("mr merge", "mr accept")
        )
        if merges and not Args(call.words, options(REPOSITORY)).helps:
            return True
    for argv in parse(command).commands:
        for start in positions(argv):
            name = program(argv[start])
            # `…/pulls/$(gh pr view --json number)/merge`: значение неизвестно, а адрес известен.
            if name in API_CLIENTS and _api_merge(
                name, list(map(solid, argv[start + 1 :]))
            ):
                return True
    return False


def _creates(call: ForgeCall) -> bool:
    """Создаёт ли вызов PR/MR: `gh pr create|new`, `glab mr create|new` или POST `glab api` к
    `merge_requests` (#1266, #1321)."""
    verbs, values = CREATES[call.name]
    if call.verbs in verbs:
        return not Args(call.words, values).helps
    text = " ".join([call.name, call.verbs, *call.words])
    return call.name == "glab" and call.verbs == "api" and bool(API_CREATE.search(text))


def creates_pr(command: str) -> bool:
    """Создаёт ли команда PR/MR, в том числе внутри `bash -c` и цепочки (#1321)."""
    return any(map(_creates, forge_calls(command)))


def create_heads(command: str) -> set[str | None]:
    """Ветки PR/MR, которые создаёт команда: None — ветка checkout, "" — ветку не определить.

    Ветку называет сама create-команда: у gh — `-H`/`--head` (без префикса `owner:`), у glab —
    `-s`/`--source-branch`; glab `-H`/`--head` задаёт репозиторий, а не ветку."""
    heads: set[str | None] = set()
    for call in filter(_creates, forge_calls(command)):
        if call.verbs == "api":
            heads.add(_api_source_branch(call.words))
            continue
        names = ("-H", "--head") if call.name == "gh" else ("-s", "--source-branch")
        given = Args(call.words, CREATES[call.name][1]).given(*names)
        # pflag принимает и `-H=ветка`.
        head = given[0].removeprefix("=") if given else None
        if head is not None and call.name == "gh":
            head = head.rsplit(":", 1)[-1]
        heads.add("" if head is not None and re.search(r"[$`]", head) else head)
    return heads


def _api_source_branch(words: list[str]) -> str:
    """Ветка MR из полей `glab api`: значение `source_branch=`, "" — поля нет или их несколько."""
    fields = Args(words, API_FIELDS).given(*API_FIELDS)
    pairs = [field.removeprefix("=").partition("=") for field in fields]
    branches = {value for name, _, value in pairs if name == "source_branch"}
    return branches.pop() if len(branches) == 1 else ""


def check(event: Event) -> Finding | None:
    """Правило hook-а: PR/MR сливает только человек."""
    return Finding(MERGE_REFUSAL) if merge_blocked(event.field("command")) else None


# Sentinel at the bottom of the module so importers fail closed on a truncated copy.
MODULE_COMPLETE = True
