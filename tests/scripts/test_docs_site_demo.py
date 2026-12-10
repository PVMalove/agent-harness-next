"""Демо-страница сайта: встроенная веб-консоль v4, описание разделов и 404."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEMO = ROOT / "site" / "docs" / "demo"
CONSOLE = DEMO / "console"
NAVIGATION = ROOT / "harness" / "console" / "frontend" / "src" / "navigation.ts"
PAGES = {"ru": DEMO / "index.md", "en": DEMO / "index.en.md"}
OLD_DEMO = [
    "console.html",
    "console.en.html",
    "execution-console.css",
    "execution-console.en.js",
    "execution-console.js",
    "harness-icons.js",
]
# A user home directory, not the console's input placeholder "/home/…/project".
PRIVATE = [
    re.compile(r"/home/\w"),
    *(
        re.compile(re.escape(word))
        for word in ("/var/projects", "lotsmanova", "malove", "komanda")
    ),
]
# Hosts in the build that are never loaded: synthetic fixture links, XML namespaces and the
# documentation links in React and React Router error texts.
ALLOWED_HOSTS = {
    "example.com",
    "tracker.example.test",
    "localhost",
    "www.w3.org",
    "react.dev",
    "reactrouter.com",
    "github.com",
}
ALLOWED_GITHUB = "https://github.com/ungap/url-search-params"
URL = re.compile(r"https?://([^/\s\"'`)<>\\]+)[^\s\"'`)<>\\]*")


def _routes() -> list[str]:
    """The 13 menu routes of the console (Home is the empty route)."""
    source = NAVIGATION.read_text(encoding="utf-8")
    routes = re.findall(r'\{ route: "([^"]*)", section:', source)
    return [route or "home" for route in routes]


def _build_files() -> list[Path]:
    return [path for path in CONSOLE.rglob("*") if path.is_file()]


def test_demo_embeds_the_v4_console_in_each_language() -> None:
    for language, path in PAGES.items():
        page = path.read_text(encoding="utf-8")
        # The English page lives one level deeper (en/demo/) and embeds the one shared build.
        prefix = "../../demo/" if language == "en" else ""
        src = f"{prefix}console/index.html?lang={language}#/"

        assert f'class="ah-demo" id="ah-demo-frame" src="{src}"' in page
        assert f'href="{src}" target="_blank"' in page
        assert 'loading="lazy"' in page
        assert 'class="ah-demo-about"' in page
        assert 'id="ah-demo-title"' in page
        assert 'id="ah-demo-text"' in page
        assert "mascot.svg" in page
        assert "console.html" not in page


def test_about_block_describes_every_console_section() -> None:
    routes = _routes()

    assert len(routes) == 13
    for path in PAGES.values():
        page = path.read_text(encoding="utf-8")
        for route in routes:
            assert f"{route}: [" in page or f'"{route}": [' in page, (path.name, route)


def test_demo_build_holds_the_page_and_its_bundle() -> None:
    page = (CONSOLE / "index.html").read_text(encoding="utf-8")
    scripts = re.findall(
        r'<script type="module" crossorigin src="\./(assets/[^"]+\.js)"', page
    )

    assert scripts and all((CONSOLE / script).is_file() for script in scripts)
    assert 'href="./execution-console.css"' in page
    assert (CONSOLE / "execution-console.css").is_file()
    assert "connect-src 'none'" in page
    bundle = "\n".join(
        path.read_text(encoding="utf-8") for path in CONSOLE.glob("assets/*.js")
    )
    for route in _routes():
        if route != "home":
            assert f'"{route}"' in bundle, route
    assert "unavailable_command" in bundle
    assert list(CONSOLE.glob("assets/*.woff2"))


def test_old_hand_made_demo_is_gone() -> None:
    for name in OLD_DEMO:
        assert not (DEMO / name).exists(), name


def test_demo_build_holds_no_private_path_or_name() -> None:
    for path in _build_files():
        text = path.read_bytes().decode("utf-8", errors="ignore")
        for pattern in PRIVATE:
            found = pattern.search(text)
            assert found is None, (
                path.relative_to(ROOT).as_posix(),
                found and found.group(0),
            )


def test_demo_build_links_no_outside_host() -> None:
    for path in _build_files():
        if path.suffix not in {".html", ".js", ".css"}:
            continue
        text = path.read_text(encoding="utf-8")
        for match in URL.finditer(text):
            host = match.group(1).lower()
            assert host in ALLOWED_HOSTS, (path.name, match.group(0))
            if host == "github.com":
                assert match.group(0).startswith(ALLOWED_GITHUB), (
                    path.name,
                    match.group(0),
                )


def test_site_navigation_names_the_web_console() -> None:
    config = (ROOT / "site" / "mkdocs.yml").read_text(encoding="utf-8")

    assert "  - Веб-консоль: demo/index.md\n" in config
    assert "Веб-консоль: Web console" in config
    assert "- Demo: demo/index.md" not in config


def test_404_page_keeps_the_mascot_and_a_way_back() -> None:
    page = (ROOT / "site" / "overrides" / "404.html").read_text(encoding="utf-8")

    assert '{% extends "main.html" %}' in page
    assert "ah-404" in page
    assert "'assets/mascot.svg' | url" in page
    assert "'getting-started/' | url" in page
    assert ">Веб-консоль</a>" in page
    assert ">Web console</a>" in page
