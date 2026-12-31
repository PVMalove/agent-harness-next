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
from pathlib import Path
from typing import (
    TYPE_CHECKING,
    Dict,
    FrozenSet,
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
    from harness.project.hooks.command_options import options
    from harness.project.hooks.file_effects import LOCAL, WRITES, Step, steps
    from harness.project.hooks.guard_rules import Finding
    from harness.project.hooks.shell_parser import (
        CODE,
        CONTAINER,
        INTERPRETER,
        PASSES,
        PRINTERS,
        PROGRAM,
        SHELLS,
        Call,
        calls,
        only_shows,
        program,
        reads_code,
    )
else:
    import adapters  # sibling in the installed hooks directory (sys.path[0])
    import approvals
    import mcp_calls
    import pr_commands
    from adapters.base import MCP
    from command_options import options
    from file_effects import LOCAL, WRITES, steps
    from guard_rules import Finding
    from shell_parser import (
        CODE,
        CONTAINER,
        INTERPRETER,
        PASSES,
        PRINTERS,
        PROGRAM,
        SHELLS,
        Call,
        calls,
        only_shows,
        program,
        reads_code,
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
    Значения глобальных опций (`aws --profile prod`) словами не считаются: их называет `VALUES`.
    С одним из слов `safe` команда ничего не меняет."""

    reason: str
    does: str
    instead: str
    commands: str
    safe: str = "(?!)"


# Скрипт или цель сборки, которая по имени выкладывает результат: `npm run deploy:prod`.
DEPLOYS = (
    r"(?!.*(?:build|check|dev|dry|lint|local|plan|preview|status|test))(?:.*[:_-])?(?:deploy|publish)"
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
        npm|pnpm|yarn|bun|turbo run {DEPLOYS}
        yarn|pnpm|bun|nx|turbo {DEPLOYS}
        yarn workspace \S+ {DEPLOYS}
        yarn workspace \S+ run {DEPLOYS}
        nx run \S+:{DEPLOYS}
        nx run-many|affected -t=deploy|--target=deploy|--targets=.*deploy.*
        make|just|task|mage|invoke|inv|fab|rake|cap|kamal ** {DEPLOYS}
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

# Опции до подкоманды и рядом с ней, после которых стоит значение.
VALUES = {
    name: options(line)
    for names, line in {
        "aws": "--profile --region --output --endpoint-url --query --ca-bundle --color"
        " --cli-connect-timeout --cli-read-timeout",
        "gcloud": "--account --configuration --format --project --region --zone",
        "az": "-g -n -o --name --output --query --resource-group --subscription",
        "kubectl oc": "-f -l -n -o --as --cluster --context --filename --kubeconfig --namespace"
        " --output --selector --user",
        "helm helmfile": "-e -f -n --environment --file --kube-context --kubeconfig --namespace"
        " --set --values --version",
        "docker podman nerdctl": "-c -f -H -l --config --context --file --host --log-level"
        " --project-directory --project-name",
        "docker-compose": "-f -p --file --project-directory --project-name",
        "npm": "-w --prefix --workspace",
        "pnpm": "-C -F --dir --filter",
        "yarn bun": "-F --cwd --filter",
        "turbo nx": "-p --filter --project --projects",
        "make gmake": "-C -f -I -o -W --directory --file --makefile",
        "just": "-d -f --justfile --set --working-directory",
        "task": "-d -t --dir --taskfile",
        "gh glab": "-R --repo --hostname",
        "vault": "-address -namespace",
    }.items()
    for name in names.split()
}
# Команда только рассказывает о себе или показывает, что сделала бы.
HARMLESS = re.compile(
    r"--?help|--dry-?run(?:=(?!none|false).*)?|(?i:-whatif)|--server-dry-run"
)
LOADERS = frozenset(
    ".downloaddata .downloadfile .downloadstring aria2c curl fetch http https invoke-restmethod"
    " invoke-webrequest irm iwr wget xh".split()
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


def _script(call: Call) -> int:
    """Индекс файла скрипта в аргументах оболочки или интерпретатора; -1 — скрипта нет или его
    только проверяют: `bash -n x.sh`, `node --check x.js`."""
    shell = call.name in SHELLS
    if not shell and not INTERPRETER.fullmatch(call.name):
        return -1
    for index, word in enumerate(call.args):
        if word == "-m":
            return index + 1 if index + 1 < len(call.args) else -1
        if not word.startswith("-"):
            return index
        code = re.fullmatch(
            r"-\w*[cn]\w*" if shell else r"-\w*[ce]|--(?:eval|check)", word
        )
        if code:
            return -1
    return -1


def _calls(argv: List[str], machine: str) -> Iterator[Call]:
    """Программа `argv`, программы, которые запускают её аргументы, и их скрипты: `python x.py`."""
    for call in calls(argv, machine):
        yield call
        index = _script(call)
        if index >= 0:
            name, rest = program(call.args[index]), call.args[index + 1 :]
            yield Call(name, rest, call.machine, call.start + 1 + index)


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


def _ordered(
    words: Sequence[str], args: Sequence[str], values: FrozenSet[str]
) -> Optional[List[str]]:
    """Слова подкоманды по порядку; опции и их значения можно пропустить."""
    given: List[Tuple[str, bool]] = []
    after = ""
    for word in args:
        if word.startswith("-") and len(word) > 1:
            after = word
            continue
        if after not in values:
            # Незнакомая опция: слово после неё — её значение или подкоманда.
            given.append((word, bool(after)))
        after = ""

    def fits(at: int, index: int, anywhere: bool) -> Optional[List[str]]:
        if at == len(words):
            return []
        if words[at] == "**":
            return fits(at + 1, index, True)
        while index < len(given):
            word, doubtful = given[index]
            if re.fullmatch(words[at], word):
                rest = fits(at + 1, index + 1, False)
                if rest is not None:
                    return [word, *rest]
            if not (doubtful or anywhere):
                return None
            index += 1
        return None

    return fits(0, 0, False)


def _match(call: Call) -> Iterator[Tuple[Danger, str]]:
    """Строки каталога, под которые подходит команда, и её опасная часть."""
    known = PATTERNS.get(call.name) or PATTERNS.get(
        call.name.partition(".")[0] + "*", []
    )
    given = [word.partition("=")[0] for word in call.args if word.startswith("-")]
    given += [*call.args, *_pairs(call.args)]
    for pattern in known:
        values = VALUES.get(call.name, frozenset())
        words = _ordered(pattern.words, call.args, values)
        chosen = [
            next((word for word in given if re.fullmatch(option, word)), "")
            for option in pattern.options
        ]
        if (
            words is None
            or not all(chosen)
            or _harmless(call.args, pattern.danger.safe)
            or only_shows(call.name, call.args)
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
        return call.machine == CONTAINER or any(map(os.environ.get, CONTAINERS))
    if danger.reason in (PUBLIC, SHARED):
        cluster = call.name in CLUSTER_CLIENTS and _local_cluster(call.args)
        return cluster or _local(call.args)
    return bool(TRIAL.search(" ".join(call.args)) or TRIAL_ENVIRONMENT.search(command))


# --- то, чего не выразить строкой каталога ---


def _refusal(reason: str, does: str, shown: str, instead: str) -> Finding:
    return Finding(f"команда {does}: `{shown}`. {instead}", reason)


def _started(argv: List[str]) -> str:
    """Файл, который запускает команда, в том числе через обёртку: `./x.sh`, `timeout 5 bash x.sh`,
    `source x.sh`; "" — никакой."""
    last = list(calls(argv))[-1]
    if last.name in (".", "source"):
        return "".join(last.args[:1])
    if last.name in SHELLS or INTERPRETER.fullmatch(last.name):
        index = _script(last)
        return last.args[index] if index >= 0 else ""
    word = argv[last.start]
    return word if "/" in word or last.start else ""


def _saved(chain: List[Step], call: Call) -> Set[str]:
    """Имена файлов, в которые конвейер сохранил то, что скачал."""
    paths = [e.path for step in chain for e in step.effects if e.kind == WRITES]
    if call.name == "wget" or any(map(KEEPS_NAME.fullmatch, call.args)):
        paths += [word.split("?")[0] for word in call.args if "://" in word]
    return {os.path.basename(path) for path in paths if os.path.basename(path)}


def _foreign_code(
    found: List[Step], index: int, called: List[Call]
) -> Optional[Finding]:
    """Запускает ли команда то, что сама скачала или раскодировала: этого кода никто не видел."""
    step = found[index].found
    source = next((c for c in called if c.name in LOADERS and not _local(c.args)), None)
    hidden = DECODES.match(" ".join([program(step.argv[0]), *step.argv[1:]]))
    if step.place.machine == CONTAINER or not (source or hidden):
        return None
    chain = [
        other
        for other in found[index:]
        if other.found.pipeline == step.pipeline
        and other.found.place.output == step.place.output
    ]
    runs_it = step.place.output in (CODE, PROGRAM) or any(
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
    found: List[Step], index: int, called: List[Call], command: str
) -> Optional[Finding]:
    """SQL, который сотрёт данные: в аргументах клиента базы и в том, что он получит на stdin."""
    call = next((call for call in called if call.name in CLIENTS), None)
    if call is None:
        return None
    own = found[index].found
    texts = [*call.args, *own.stdin]
    for other in found:
        step = other.found
        name = program(step.argv[0]) if step.argv else ""
        if (step.pipeline, step.stage) in own.within:
            texts += step.stdin  # `ssh host psql <<SQL`
        elif step.pipeline == own.pipeline and step.stage < own.stage:
            texts += step.argv[1:] if name in PRINTERS else []
            texts += step.stdin if name in PASSES else ()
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
    """Вызов, который правила не смогли перевести в команду или правку файла."""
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
        f"инструмент `{name}` {does}. Назови человеку, что именно изменится.",
        reason,
    )


def check(event: Event) -> Optional[Finding]:
    """Правило hook-а: команду, которую не отменить, сначала одобряет человек."""
    if event.profile == MCP:
        return _check_call(event)
    command = event.field("command")
    found = steps(command, event.text("cwd"))
    for index, step in enumerate(found):
        called = list(_calls(step.found.argv, step.found.place.machine))
        for call in called:
            for danger, shown in _match(call):
                if not _excused(danger, call, command):
                    return _refusal(danger.reason, danger.does, shown, danger.instead)
            if finding := _settings(call) or _unrestricted(call):
                return finding
        if called and (
            finding := _foreign_code(found, index, called)
            or _sql(found, index, called, command)
        ):
            return finding
    return None
