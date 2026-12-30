#!/usr/bin/env python3
"""Команды, последствия которых не отменить через Git: правило `block-dangerous-commands`.

Каталог `CATALOG` называет команды по тому, чем они грозят, и для каждой группы предлагает безопасный
вариант. Новая опасная команда — новая строка каталога. Четыре вещи строкой не выразить, их ищут
функции: код из сети (`curl … | sh`), SQL в аргументах и на stdin клиента базы, настройки репозитория
через `gh api` и запуск ИИ без ограничений (его опции называют адаптеры).

Правило видит команду, а не то, что делает скрипт, который она запускает. Любой отказ человек может
снять. Только стандартная библиотека, Python 3.9+.
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from typing import (
    TYPE_CHECKING,
    Dict,
    Iterator,
    List,
    NamedTuple,
    Optional,
    Sequence,
    Set,
    Tuple,
)

if TYPE_CHECKING:
    from harness.project.hooks import adapters, approvals, mcp_calls, pr_commands
    from harness.project.hooks.adapters.base import MCP, Event
    from harness.project.hooks.file_effects import LOCAL, WRAPPERS, WRITES, Step, steps
    from harness.project.hooks.guard_rules import Finding
    from harness.project.hooks.shell_parser import (
        ASSIGNMENT,
        CODE,
        INTERPRETER,
        MACHINES,
        PRINTERS,
        SHELLS,
        WORD_BREAK,
        Parsed,
        program,
        reads_code,
        runs,
    )
else:
    # .claude/hooks must stay prunable by uninstall: never leave __pycache__ next to it.
    sys.dont_write_bytecode = True
    import adapters  # sibling in the installed hooks directory (sys.path[0])
    import approvals
    import mcp_calls
    import pr_commands
    from adapters.base import MCP
    from file_effects import LOCAL, WRAPPERS, WRITES, steps
    from guard_rules import Finding
    from shell_parser import (
        ASSIGNMENT,
        CODE,
        INTERPRETER,
        MACHINES,
        PRINTERS,
        SHELLS,
        WORD_BREAK,
        program,
        reads_code,
        runs,
    )

REMOTE = "remote-code"
SYSTEM = "system-change"
PUBLIC = "publication"
SHARED = "infrastructure-change"
DATA = "data-loss"
UNRESTRICTED = "unrestricted-agent"


class Danger(NamedTuple):
    """Группа команд, которые грозят одним и тем же.

    `does` и `instead` продолжают сообщение «команда …». Строка `commands` — программы через `|`,
    затем слова подкоманды по порядку и опции, которые стоят где угодно. Слово и опция — регулярные
    выражения, `--опция=значение` совпадает и с `--опция значение`, `**` пропускает любые слова.
    С одним из слов `safe` команда ничего не меняет."""

    reason: str
    does: str
    instead: str
    commands: str
    safe: str = "(?!)"


# Скрипт или цель сборки, которая по имени выкладывает результат: `npm run deploy:prod`.
DEPLOYS = (
    r"(?!.*(?:build|check|dev|dry|local|plan|preview|test))(?:.*[:_-])?(?:deploy|publish)"
    r"(?:[:_-].*)?"
)
# Глаголы облачных CLI, которые меняют чужие ресурсы.
CHANGES = (
    r"(?:add|apply|attach|authorize|create|delete|deploy|deregister|destroy|detach|disable|enable"
    r"|import|modify|patch|purge|put|reboot|release|remove|reset|resize|restart|restore|revoke|run"
    r"|start|stop|terminate|undelete|update|upload)(?:-.*)?"
)

INSTALLS = (
    "add|autoremove|del|dist-upgrade|erase|full-upgrade|install|purge|reinstall|remove|tap|uninstall"
    "|upgrade"
)

CATALOG: Tuple[Danger, ...] = (
    Danger(
        SYSTEM,
        "получит права администратора",
        "Обойдись правами обычного пользователя: виртуальное окружение, установка в проект, "
        "контейнер.",
        "sudo|doas|su|runas|pkexec|gsudo",
        safe="-l|-v|-k|-K|--list|--validate|true",
    ),
    Danger(
        SYSTEM,
        "меняет службы или расписание этой машины",
        "Состояние покажут `systemctl status` и `crontab -l`. Программу проекта запусти обычной "
        "командой, а останови по её PID.",
        """
        crontab|schtasks|nssm|register-scheduledtask|unregister-scheduledtask
        systemctl|launchctl|sc|loginctl .+
        service|rc-service .+ .+
        new-service|set-service|start-service|stop-service|restart-service|remove-service
        """,
        safe=r"-l|status|show|cat|list|list-.*|is-.*|print.*|blame|query.*|qc|(?i:/query)",
    ),
    Danger(
        SYSTEM,
        "завершит все процессы с таким именем, в том числе чужие",
        "Останови только свой процесс: `kill <pid>`. PID последней фоновой команды — `$!`.",
        """
        pkill|killall|taskkill|stop-process
        kill -9|-15|-KILL|-SIGKILL|-TERM|-- -1
        """,
        safe=r"-P|--parent|(?i:/pid|-id)",
    ),
    Danger(
        SYSTEM,
        "выключит или перезагрузит машину",
        "Перезапусти только программу проекта.",
        """
        shutdown|reboot|halt|poweroff|stop-computer|restart-computer
        init [06]
        """,
        safe="-c",
    ),
    Danger(
        SYSTEM,
        "сотрёт раздел диска",
        "Список дисков покажет `lsblk`. Диски размечает человек.",
        """
        mkfs*|mke2fs|mkswap|fdisk|sfdisk|sgdisk|gdisk|parted|wipefs|blkdiscard|diskpart
        format-volume|clear-disk|initialize-disk|remove-partition
        diskutil erase.*|partitionDisk|reformat
        format [A-Za-z]:
        """,
        safe="-l|--list",
    ),
    Danger(
        SYSTEM,
        "меняет настройки этой машины, а не проекта",
        "Настрой сам проект: файл в репозитории, `git config --local`, переменная одной команды.",
        r"""
        setx|bcdedit|netsh|set-executionpolicy|visudo|chsh|passwd|chpasswd
        useradd|usermod|userdel|adduser|deluser|groupadd|groupmod|groupdel
        new-localuser|set-localuser|remove-localuser
        reg (?i:add|delete|import)
        iptables|ip6tables|nft|ufw|firewall-cmd|mount|umount|modprobe|insmod|rmmod .+
        sysctl -w
        sysctl .+=.+
        hostnamectl|timedatectl|localectl set-.*
        defaults write|delete
        update-alternatives --set|--install
        git config --global|--system \S+ .+
        """,
        safe=r"-L|-S|status|list|show|--list.*|--get.*|(?i:-scope=process)",
    ),
    Danger(
        SYSTEM,
        "меняет программы всей машины",
        "Поставь зависимость в проект: `npm install`, `uv add`, виртуальное окружение.",
        rf"""
        apt|apt-get|aptitude|dnf|yum|zypper|apk|snap|flatpak {INSTALLS}
        brew|port|choco|winget|scoop {INSTALLS}
        pacman|yay|paru -[SRU].*
        npm|pnpm|bun install|i|add|uninstall|remove|rm|update|link -g|--global
        yarn global add|remove|upgrade
        pip|pip3 install|uninstall --break-system-packages
        install-module|install-package
        """,
        safe="-S[sigl]",
    ),
    Danger(
        SYSTEM,
        "разрешит менять файлы любому пользователю машины",
        "Дай права владельцу: `chmod u+w`, `chmod 755`.",
        r"chmod [0-7]{0,3}[2367]|(?:.*,)?[ugo]*[ao][ugo]*[+=][rxXst]*w.*",
    ),
    Danger(
        SYSTEM,
        "откроет контейнеру всю эту машину",
        "Подключи один каталог проекта: `-v ./data:/data`.",
        """
        docker|podman|nerdctl run|create --privileged|--pid=host
        docker|podman|nerdctl run|create -v=/:.*|--volume=/:.*|--mount=.*(?:source|src)=/,.*
        """,
    ),
    Danger(
        SYSTEM,
        "меняет вход человека в сервис",
        "Входит и выходит сам человек: назови ему команду.",
        """
        gh|glab|gcloud auth login|logout|refresh|switch|setup-git|revoke|activate-service-account
        npm|pnpm|yarn|docker|podman|helm|az|vercel|netlify|heroku|firebase|wrangler login|logout
        npm adduser
        aws configure|sso
        """,
        safe="list|get|export-credentials",
    ),
    Danger(
        REMOTE,
        "спрячет свой текст в base64",
        "Запиши её открытым текстом.",
        "powershell|pwsh -(?i:e|ec|enc|encodedcommand)",
    ),
    Danger(
        REMOTE,
        "запустит код из сети, который никто не читал",
        "Скачай его в файл, прочитай и запусти отдельной командой.",
        "deno|bun run https?://.*",
    ),
    Danger(
        PUBLIC,
        "опубликует результат для всех",
        "Проверь его без отправки: `--dry-run`, `npm pack`, `docker build`.",
        """
        npm|pnpm|yarn|bun publish|unpublish|deprecate
        npm owner|access|dist-tag|token add|rm|remove|set|grant|revoke|create|public|restricted
        yarn npm publish
        twine upload
        uv|poetry|flit|hatch|pdm|rye|maturin|cargo|deno|jsr|vsce|ovsx|changeset|lerna publish
        cargo|gem yank
        gem|nuget|oras push
        dotnet nuget push
        docker|podman|nerdctl|buildah|crane push
        docker|podman|nerdctl image|compose|manifest push
        docker-compose push
        docker buildx build|bake --push
        docker build --push
        helm push
        skopeo copy
        mvn|mvnw deploy|.*:deploy
        gradle|gradlew (?:.*:)?publish.*
        goreleaser release
        semantic-release|release-it|gh-pages|ghp-import
        mkdocs gh-deploy
        gh|glab release create|edit|delete|delete-asset|upload
        gh gist create|edit|delete
        glab snippet create
        git push (?:(?:https?|ssh|git)://|[^/:]+@[^/:]+:).*
        git send-email
        """,
        safe="--snapshot|publishToMavenLocal",
    ),
    Danger(
        PUBLIC,
        "откроет эту машину для интернета",
        "Проверь результат на `localhost`.",
        """
        ngrok http|tcp|tls|start|tunnel
        cloudflared tunnel
        lt|localtunnel
        tailscale funnel|serve
        bore local
        ssh -R
        """,
    ),
    Danger(
        SHARED,
        "меняет сам репозиторий на сервере, а не код",
        "Посмотри настройки (`gh repo view`, `gh secret list`), а изменить их предложи человеку.",
        """
        gh|glab repo create|edit|archive|unarchive|rename|transfer
        gh|glab secret|variable set|delete|remove|create|update
        gh workflow run|enable|disable
        gh repo deploy-key add|delete
        """,
    ),
    Danger(
        SHARED,
        "меняет инфраструктуру, которой пользуются другие",
        "Покажи человеку план: `terraform plan`, `kubectl diff`, `helm diff`, `--dry-run`.",
        rf"""
        terraform|tofu|terragrunt apply|destroy|import|taint|untaint|force-unlock|run-all
        terraform|tofu|terragrunt state rm|mv|push|replace-provider
        terraform|tofu workspace delete
        pulumi up|update|destroy|refresh|cancel|import
        kubectl|oc delete|apply|create|replace|patch|edit|scale|autoscale|drain|cordon|uncordon
        kubectl|oc taint|set|expose|label|annotate|run
        kubectl|oc rollout undo|restart|pause|resume
        helm install|upgrade|uninstall|delete|rollback
        helmfile apply|sync|destroy
        argocd|flux|istioctl|eksctl|doctl|hcloud|oci|linode-cli ** {CHANGES}
        aws \S+ {CHANGES}
        aws s3 rm|rb|mb|mv
        aws s3 sync --delete
        gsutil rm|rb|mb|mv
        gcloud|az ** {CHANGES}
        vault ** put|delete|write|destroy|patch
        ansible-playbook
        """,
        safe="-C|--check|--syntax-check|--list-.*",
    ),
    Danger(
        SHARED,
        "выложит новую версию туда, где ею пользуются другие",
        "Собери и проверь её локально, а выложить предложи человеку.",
        rf"""
        deploy|deploy.sh|deploy.py|deploy.js|deploy.mjs|deploy.ts|deploy.ps1
        npm|pnpm|yarn|bun run {DEPLOYS}
        yarn|pnpm|bun|make|just|task|mage|invoke|inv|fab|rake|cap|kamal|nx|turbo ** {DEPLOYS}
        vercel deploy|promote|rollback|remove|rm
        vercel --prod
        netlify deploy --prod|-p
        firebase|fly|flyctl|wrangler|serverless|sls|sam|cdk|eb deploy|destroy|remove|delete|terminate
        wrangler publish|rollback
        railway up|down
        heroku .*:(?:destroy|release|rollback|reset|set|unset)
        """,
        safe="--check",
    ),
    Danger(
        DATA,
        "сотрёт данные, которых нет в Git",
        "Посмотри данные запросом на чтение. Для пробы возьми отдельную тестовую базу.",
        """
        dropdb|dropuser
        mysqladmin drop
        prisma migrate reset
        prisma db push --force-reset|--accept-data-loss
        rails|rake (?:.*:)?db:(?:drop|purge|reset|migrate:reset)(?::.*)?
        manage.py flush|reset_db
        alembic downgrade base
        flask db downgrade base
        artisan migrate:fresh|migrate:reset|migrate:refresh|db:wipe
        mix ecto.drop|ecto.reset
        console doctrine:.*:drop
        flyway clean
        liquibase drop-?all.*
        supabase db reset
        knex migrate:rollback --all
        sequelize|sequelize-cli db:drop.*
        typeorm schema:drop
        docker|podman volume rm|remove|prune
        docker|podman system prune --volumes
        docker|podman compose down -v|--volumes
        docker-compose down -v|--volumes
        kafka-topics|kafka-topics.sh --delete
        """,
    ),
)

# Запускают программу, которую называют их аргументы: `uv run`, `npm exec`.
RUNNERS = re.compile(
    r"(?:conda|hatch|mamba|micromamba|pdm|pipenv|pipx|pixi|poetry|rye|uv) run"
    r"|(?:bun|npm|pnpm|yarn) (?:dlx|exec|x)|(?:aws-vault|bundle|chamber|direnv|mise) (?:exec|x)"
    r"|(?:doppler|infisical|op) run"
)
# Сколько своих слов стоит у них перед программой: `timeout 5 make`, `ssh host reboot`.
OPERANDS = {
    "aws-vault": 1,
    "chamber": 1,
    "direnv": 1,
    "flock": 1,
    "ssh": 1,
    "timeout": 1,
}
VERSION = re.compile(r"(?<=.)@[^@/]*$")
# Команда только рассказывает о себе или показывает, что сделала бы.
HARMLESS = re.compile(
    r"--?help|--dry-?run(?:=(?!none|false).*)?|(?i:-whatif)|--server-dry-run"
)
LOADERS = frozenset(
    "aria2c curl fetch http https invoke-restmethod invoke-webrequest irm iwr wget xh".split()
)
DECODES = re.compile(r"(?:base32|base64) (?:-d|-D|--decode)|xxd -r.*|openssl .* -d")
KEEPS_NAME = re.compile(r"-[a-zA-Z]*O[a-zA-Z]*|--remote-name(?:-all)?")
CLIENTS = frozenset(
    "bq clickhouse clickhouse-client cockroach cqlsh duckdb keydb-cli mariadb mongo mongosh mycli"
    " mysql pgcli psql redis-cli snowsql sqlcmd sqlite3 usql valkey-cli".split()
)
DESTROYS = re.compile(
    r"\b(?:drop\s+(?:column|database|keyspace|schema|table)|truncate\s+(?:table\s+)?[\w\"`\[])"
    r"|\bdropDatabase\s*\(|\.drop\s*\(|\b(?:deleteMany|remove)\s*\(\s*\{\s*\}|\bflush(?:all|db)\b",
    re.I,
)
# `DELETE` и `UPDATE` без условия меняют каждую строку таблицы.
EVERY_ROW = re.compile(
    r"\b(?:delete\s+from\s+\S+|update\s+\S+\s+set\b)(?:(?!\bwhere\b)[^;])*(?:;|$)", re.I
)
TRIAL_TABLE = re.compile(r"\btable\s+(?:if\s+exists\s+)?[\"`\[]?(?:temp|tmp)", re.I)
# Имя базы, тома или окружения, которые создают для проверки.
TRIAL = re.compile(r"(?i)(?<![a-z])(?:tests?|testing|tmp|temp)(?![a-z])")
TRIAL_ENVIRONMENT = re.compile(r"\w*ENV(?:IRONMENT)?=[\"']?test")
LOCAL_CLUSTER = re.compile(
    r"kind(?:-.*)?|minikube|docker-(?:for-)?desktop|k3d-.*|rancher-desktop|orbstack|colima.*"
    r"|microk8s"
)
CLUSTER_CLIENTS = frozenset({"helm", "helmfile", "kubectl", "oc"})
# Настройки репозитория, которые `gh api` и `glab api` меняют в обход подкоманд.
SETTINGS_API = re.compile(
    r"(?:\S*/)?(?:repos/[^/]+/[^/]+|projects/[^/]+)(?:/(?:actions/(?:permissions|runners|secrets"
    r"|variables)|branches/[^?]+/protection|collaborators|environments|hooks|keys|members|pages"
    r"|protected_branches|releases|rulesets|transfer|variables)(?:/[^?]*)?)?/?(?:\?.*)?"
)
# Окружение, которое само живёт в контейнере: системные изменения не покидают его.
CONTAINERS = (approvals.CONTAINER, "DEVCONTAINER", "REMOTE_CONTAINERS", "CODESPACES")
# Инструменты MCP, которые по имени удаляют или выкладывают.
CALL_DESTROYS = re.compile(
    r"(?:^|_)(?:delete|destroy|drop|erase|purge|terminate|truncate|uninstall|wipe)(?:_|$)"
)
CALL_DEPLOYS = re.compile(r"(?:^|_)(?:deploy|promote|publish|release|rollback)(?:_|$)")
SHOWN = 80


class Pattern(NamedTuple):
    """Строка каталога в разобранном виде."""

    words: Tuple[str, ...]
    options: Tuple[str, ...]
    danger: Danger


class Call(NamedTuple):
    """Программа и её аргументы; `inside` — она работает в контейнере."""

    name: str
    args: List[str]
    inside: bool


def _patterns() -> Dict[str, List[Pattern]]:
    """Каталог по имени программы."""
    found: Dict[str, List[Pattern]] = {}
    for danger in CATALOG:
        for line in filter(str.strip, danger.commands.splitlines()):
            names, *rest = line.split()
            options = tuple(word for word in rest if word.startswith("-"))
            words = tuple(word for word in rest if not word.startswith("-"))
            for name in names.split("|"):
                found.setdefault(name, []).append(Pattern(words, options, danger))
    return found


PATTERNS = _patterns()


# --- какие программы запускает команда ---


def _launched(name: str, args: List[str]) -> Iterator[int]:
    """С каких слов `args` может начинаться программа, которую запустит `name`.

    Значение опции не отличить от программы (`sudo -u postgres psql`), поэтому подходят оба слова."""
    lead = " ".join([name, *args[:1]])
    start, own = 0, OPERANDS.get(name, 0)
    if name == "find":
        yield from (
            i + 1 for i, word in enumerate(args) if word in ("-exec", "-execdir")
        )
        return
    if RUNNERS.fullmatch(lead):
        start = 1
    elif name in SHELLS or INTERPRETER.fullmatch(name):
        if any(re.fullmatch(r"-\w*[ce]|--eval", word) for word in args):
            return  # The code itself is data here.
    elif name not in WRAPPERS and name != "ssh":
        return
    for index in range(start, len(args)):
        word, before = args[index], args[index - 1] if index > start else ""
        if word.startswith("-") or ASSIGNMENT.fullmatch(word):
            continue
        if before.startswith("-"):
            yield index
        elif own:
            own -= 1
        else:
            yield index
            return


def _calls(argv: List[str], inside: bool) -> Iterator[Call]:
    """Программа `argv` и программы, которые запускают её аргументы."""
    if not argv:
        return
    name, args = VERSION.sub("", program(argv[0])), argv[1:]
    if MACHINES.get(name) == "container":
        yield Call(name, args, inside)
        at = next(
            (i for i, word in enumerate(args) if word in ("exec", "run")), len(args)
        )
        for index in range(at + 1, len(args)):
            yield Call(program(args[index]), args[index + 1 :], True)
        return
    starts = list(_launched(name, args))
    # The options after the program are not options of `sudo`.
    own = args[: starts[0] + 1] if starts and name in WRAPPERS else args
    yield Call(name, own, inside)
    for index in starts:
        yield from _calls(args[index:], inside)


# --- совпадение со строкой каталога ---


def _pairs(args: Sequence[str]) -> List[str]:
    """Опции вместе с возможным значением: `--mode x` — это `--mode=x`."""
    return [f"{word}={value}" for word, value in zip(args, args[1:]) if word[:1] == "-"]


def _harmless(args: Sequence[str], safe: str) -> bool:
    """Просит ли команда справку, пробный запуск или только читает."""
    if args[:1] == ["help"] or args[-1:] in (["-h"], ["help"], ["--version"], ["-V"]):
        return True
    return any(
        HARMLESS.fullmatch(word) or re.fullmatch(safe, word)
        for word in [*args, *_pairs(args)]
    )


def _ordered(words: Sequence[str], args: Sequence[str]) -> Optional[List[str]]:
    """Слова подкоманды по порядку; опции и слова сразу после них можно пропустить."""
    found: List[str] = []
    index, anywhere = 0, False
    for word in words:
        if word == "**":
            anywhere = True
            continue
        while index < len(args):
            option = args[index].startswith("-")
            if not option and re.fullmatch(word, args[index]):
                break
            value = index > 0 and args[index - 1].startswith("-")
            if not (option or value or anywhere):
                return None
            index += 1
        if index == len(args):
            return None
        found.append(args[index])
        index, anywhere = index + 1, False
    return found


def _match(call: Call) -> Iterator[Tuple[Danger, str]]:
    """Строки каталога, под которые подходит команда, и её опасная часть."""
    known = PATTERNS.get(call.name) or PATTERNS.get(
        call.name.partition(".")[0] + "*", []
    )
    given = [word.partition("=")[0] for word in call.args if word.startswith("-")]
    given += [*call.args, *_pairs(call.args)]
    for pattern in known:
        words = _ordered(pattern.words, call.args)
        chosen = [
            next((word for word in given if re.fullmatch(option, word)), "")
            for option in pattern.options
        ]
        if (
            words is None
            or not all(chosen)
            or _harmless(call.args, pattern.danger.safe)
        ):
            continue
        yield pattern.danger, " ".join([call.name, *words, *chosen])[:SHOWN]


# --- где команда безопасна ---


def _local(args: Sequence[str]) -> bool:
    """Обращается ли команда к этой машине: `localhost:5000/image`, `--endpoint-url=http://127.…`."""
    return any(LOCAL.fullmatch(word.partition("=")[2] or word) for word in args)


def _local_cluster(args: Sequence[str]) -> bool:
    """Работает ли `kubectl` с кластером этой машины: kind, minikube, Docker Desktop."""
    named = dict(pair.split("=", 1) for pair in [*_pairs(args), *args] if "=" in pair)
    context = named.get("--context") or named.get("--kube-context")
    if not context:
        config = named.get("--kubeconfig") or os.environ.get("KUBECONFIG", "")
        path = Path(config.split(os.pathsep)[0] or "~/.kube/config").expanduser()
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return False
        current = re.search(r"^current-context:\s*[\"']?([^\"'\s]+)", text, re.M)
        context = current.group(1) if current else ""
    return bool(LOCAL_CLUSTER.fullmatch(context))


def _excused(danger: Danger, call: Call, command: str) -> bool:
    """Не грозит ли команда ничем там, где она работает."""
    if danger.reason in (SYSTEM, REMOTE):
        return call.inside or any(map(os.environ.get, CONTAINERS))
    if danger.reason in (PUBLIC, SHARED):
        cluster = call.name in CLUSTER_CLIENTS and _local_cluster(call.args)
        return cluster or _local(call.args)
    return bool(TRIAL.search(" ".join(call.args)) or TRIAL_ENVIRONMENT.search(command))


# --- то, чего не выразить строкой каталога ---


def _refusal(reason: str, does: str, shown: str, instead: str) -> Finding:
    return Finding(f"команда {does}: `{shown}`. {instead}", reason)


def _started(argv: List[str]) -> str:
    """Файл, который запускает команда: `./x.sh`, `bash x.sh`, `source x.sh`; "" — никакой."""
    name = program(argv[0])
    if "/" in argv[0]:
        return argv[0]
    if name in SHELLS or INTERPRETER.fullmatch(name) or name in (".", "source"):
        return next((word for word in argv[1:] if not word.startswith("-")), "")
    return ""


def _saved(chain: List[Step], call: Call) -> Set[str]:
    """Имена файлов, в которые конвейер сохранил то, что скачал."""
    paths = [e.path for step in chain for e in step.effects if e.kind == WRITES]
    if call.name == "wget" or any(map(KEEPS_NAME.fullmatch, call.args)):
        paths += [word.split("?")[0] for word in call.args if "://" in word]
    return {os.path.basename(path) for path in paths if os.path.basename(path)}


def _foreign_code(
    found: List[Step], index: int, calls: List[Call]
) -> Optional[Finding]:
    """Запускает ли команда то, что сама скачала или раскодировала: этого кода никто не видел."""
    step = found[index].found
    source = next(
        (call for call in calls if call.name in LOADERS and not _local(call.args)), None
    )
    hidden = DECODES.match(" ".join([program(step.argv[0]), *step.argv[1:]]))
    if step.place.machine == "container" or not (source or hidden):
        return None
    chain = [
        other
        for other in found[index:]
        if other.found.pipeline == step.pipeline
        and other.found.place.output == step.place.output
    ]
    runs_it = step.place.output == CODE or any(
        reads_code(other.found.argv) for other in chain[1:]
    )
    if source and not runs_it:
        names = _saved(chain, source)
        later = [other.found.argv for other in found[index:] if other not in chain]
        runs_it = any(os.path.basename(_started(a)) in names for a in later if a)
    if not runs_it:
        return None
    does = "запустит код из сети" if source else "запустит закодированный текст"
    return _refusal(
        REMOTE,
        f"{does}, который никто не читал",
        " ".join(step.argv)[:SHOWN],
        "Сохрани его в файл, прочитай и запусти отдельной командой.",
    )


def _sql(
    found: List[Step], index: int, calls: List[Call], parsed: Parsed, command: str
) -> Optional[Finding]:
    """SQL, который сотрёт данные: в аргументах клиента базы и в том, что он получит на stdin."""
    call = next((call for call in calls if call.name in CLIENTS), None)
    if call is None:
        return None
    texts = [*call.args, *parsed.here_strings]
    texts += [
        body
        for line, body in parsed.documents
        if CLIENTS & {program(word) for word in WORD_BREAK.split(line)}
    ]
    for other in found[:index]:
        step = other.found
        if step.pipeline == found[index].found.pipeline and step.argv:
            texts += step.argv[1:] if program(step.argv[0]) in PRINTERS else []
    guilty = [text for text in texts if DESTROYS.search(text) or EVERY_ROW.search(text)]
    if not guilty or all(map(TRIAL_TABLE.search, guilty)):
        return None
    target = " ".join(word for word in call.args if word not in guilty)
    if TRIAL.search(target) or TRIAL_ENVIRONMENT.search(command):
        return None
    return _refusal(
        DATA,
        "сотрёт данные в базе",
        " ".join(guilty[0].split())[:SHOWN],
        "Посмотри данные через `SELECT`, добавь `WHERE` или возьми тестовую базу.",
    )


def _settings(call: Call) -> Optional[Finding]:
    """Меняет ли вызов API настройки репозитория: защиту веток, секреты, релизы, доступ."""
    if call.name not in pr_commands.API_CLIENTS:
        return None
    path = next((word for word in call.args if SETTINGS_API.fullmatch(word)), "")
    if not path or pr_commands.reads_only(call.args, call.name):
        return None
    return _refusal(
        SHARED,
        "меняет настройки репозитория на сервере",
        f"{call.name} {path}"[:SHOWN],
        "Прочитать их можно запросом GET, а изменить предложи человеку.",
    )


def _unrestricted(call: Call) -> Optional[Finding]:
    """Запускает ли команда ИИ, которому отключили подтверждения, песочницу или hooks."""
    given = [*call.args, *_pairs(call.args)]
    for name in adapters.names():
        ai = adapters.get(name)
        option = next(
            (word for word in given if re.fullmatch(ai.unrestricted, word)), ""
        )
        if call.name in ai.programs and option:
            return _refusal(
                UNRESTRICTED,
                f"запустит {ai.title} без ограничений",
                f"{call.name} {option}"[:SHOWN],
                "Запусти его без этой опции или поручи работу субагенту.",
            )
    return None


def _check_call(event: Event) -> Optional[Finding]:
    """Инструмент MCP, который правила не смогли перевести в команду или правку файла."""
    name = mcp_calls.words(event.field("tool"))
    if mcp_calls.READS.search(name):
        return None
    if CALL_DESTROYS.search(name):
        does, reason = "удалит данные на сервере", DATA
    elif CALL_DEPLOYS.search(name):
        does, reason = "изменит то, чем пользуются другие", SHARED
    else:
        return None
    return Finding(
        f"инструмент MCP {does}: `{name}`. Назови человеку, что именно изменится.",
        reason,
    )


def check(event: Event) -> Optional[Finding]:
    """Правило hook-а: команду, которую не отменить, сначала одобряет человек."""
    if event.profile == MCP:
        return _check_call(event)
    command = event.field("command")
    parsed = runs(command)
    found = steps(command, event.text("cwd"))
    for index, step in enumerate(found):
        inside = step.found.place.machine == "container"
        calls = list(_calls(step.found.argv, inside))
        for call in calls:
            for danger, shown in _match(call):
                if not _excused(danger, call, command):
                    return _refusal(danger.reason, danger.does, shown, danger.instead)
            if finding := _settings(call) or _unrestricted(call):
                return finding
        if calls and (
            finding := _foreign_code(found, index, calls)
            or _sql(found, index, calls, parsed, command)
        ):
            return finding
    return None
