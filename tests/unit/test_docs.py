"""Documentation et site public : pages à jour, liens et images valides, balises de référencement cohérentes."""

from __future__ import annotations

import json
import re
import sys
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urldefrag

import pytest

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "docs"
SITE = "https://wajdiaoun.github.io/any2s3/"
BLOB = "https://github.com/Wajdiaoun/any2s3/blob/main/"
sys.path.insert(0, str(ROOT / "scripts" / "docs"))
import cases  # noqa: E402

PAGES = sorted(DOCS.rglob("*.html"))


class Page(HTMLParser):
    def __init__(self, path: Path):
        super().__init__()
        self.links, self.images, self.ids, self.meta, self.alt = [], [], set(), {}, {}
        self.h1, self.title, self.ld, self._in = 0, "", "", ""
        self.canonical = self.lang = None
        self.feed(path.read_text("utf-8"))

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        self._in = tag
        if a.get("id"):
            self.ids.add(a["id"])
        if tag == "html":
            self.lang = a["lang"]
        elif tag == "h1":
            self.h1 += 1
        elif tag == "a":
            self.links.append(a["href"])
        elif tag == "img":
            self.images.append(a)
        elif tag == "meta":
            self.meta[a.get("name") or a.get("property")] = a.get("content")
        elif tag == "link" and a["rel"] == "canonical":
            self.canonical = a["href"]
        elif tag == "link" and a["rel"] == "alternate":
            self.alt[a["hreflang"]] = a["href"]
        elif tag == "link":
            self.links.append(a["href"])

    def handle_endtag(self, tag):
        self._in = ""

    def handle_data(self, data):
        if self._in == "title":
            self.title += data
        elif self._in == "script":
            self.ld += data


def _local(url: str) -> Path:
    p = DOCS / url.removeprefix(SITE)
    return p / "index.html" if p.is_dir() else p


def test_pages_are_up_to_date():
    pytest.importorskip("markdown")
    import build

    for name, content in build.outputs().items():
        assert (DOCS / name).read_text("utf-8") == content, f"docs/{name} : relancer scripts/docs/build.py"


@pytest.mark.parametrize("path", PAGES, ids=lambda p: str(p.relative_to(DOCS)))
def test_site_page(path):
    p = Page(path)
    assert p.h1 == 1
    assert 20 <= len(p.title) <= 70, len(p.title)
    assert 90 <= len(p.meta["description"]) <= 170, len(p.meta["description"])
    # adresse officielle, et traductions qui se renvoient l'une à l'autre
    assert _local(p.canonical) == path and p.alt[p.lang] == p.canonical == p.meta["og:url"]
    assert set(p.alt) == {"en", "fr", "x-default"} and p.alt["x-default"] == p.alt["en"]
    assert Page(_local(p.alt["fr" if p.lang == "en" else "en"])).alt == p.alt
    assert _local(p.meta["og:image"]).is_file()
    assert json.loads(p.ld)["url"] == p.canonical
    for im in p.images:
        assert (path.parent / im["src"]).is_file(), im["src"]
        assert im.get("width") and im.get("height")   # la page ne bouge pas pendant le chargement
        assert im["alt"] or "logo" in im["src"]
    for href in p.links:
        url, frag = urldefrag(href)
        if url.startswith(BLOB):
            assert (ROOT / unquote(url.removeprefix(BLOB))).is_file(), href
        elif not url.startswith("http"):
            target = path.parent / url if url else path
            target = target / "index.html" if target.is_dir() else target
            assert target.is_file(), href
            assert not frag or frag in Page(target).ids, href


def test_titles_and_descriptions_are_unique_and_all_pages_are_in_the_sitemap():
    pages = [Page(p) for p in PAGES]
    assert len(pages) == 8 == len({p.title for p in pages}) == len({p.meta["description"] for p in pages})
    locs = re.findall(r"<loc>(.*?)</loc>", (DOCS / "sitemap.xml").read_text("utf-8"))
    assert sorted(locs) == sorted(p.canonical for p in pages)


def _slug(title: str) -> str:
    title = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", title).replace("`", "").strip().lower()
    return re.sub(r"[^\w\- ]", "", title).replace(" ", "-")


@pytest.mark.parametrize("path", [ROOT / "README.md", ROOT / "README.fr.md", *sorted(DOCS.glob("*.md"))], ids=lambda p: p.name)
def test_markdown_links(path):
    def anchors(p):
        text = p.read_text("utf-8")
        return {_slug(h) for h in re.findall(r"^#+ (.+)$", text, re.M)} | set(re.findall(r'<a id="([^"]+)"', text))

    text = re.sub(r"```.*?```", "", path.read_text("utf-8"), flags=re.S)
    for alt, href in re.findall(r"!?\[([^\]]*)\]\(([^)\s]+)\)", text):
        url, frag = urldefrag(href)
        if url.startswith(("http", "mailto")):
            continue
        target = path.parent / unquote(url) if url else path
        assert target.exists(), href
        assert not frag or unquote(frag) in anchors(target), href


def test_documented_cases_are_real_tests():
    """Chaque cas renvoie à un test qui existe, et sa capture est bien prise dans ce test."""
    source = (ROOT / cases.E2E).read_text("utf-8")
    bodies = dict(re.findall(r"^def (test_\w+)\(.*?\n(.*?)(?=^def |\Z)", source, re.M | re.S))
    for c in cases.CASES:
        assert f'shot(page, "{c["shot"][0]}")' in bodies[c["test"]], c["id"]
        assert not c["shot"][1] or f'shot(page, "{c["shot"][1]}")' in source
    for name, path, *_ in cases.SYSTEM:
        assert f"def {name}(" in (ROOT / path).read_text("utf-8"), name
    assert "def test_pause_never_speeds_up_uploads_in_progress(" in (ROOT / "tests/unit/test_basics.py").read_text("utf-8")


def test_deployment_copies_do_not_drift():
    """Le service et la configuration nginx existent en deux exemplaires (deploy/ et paquet RPM ou ISO)."""
    import re

    def unit(path):
        own = ("Documentation=", "ExecStart=", "EnvironmentFile=", "#")
        return [x for x in (ROOT / path).read_text(encoding="utf-8").splitlines() if x.strip() and not x.startswith(own)]

    assert unit("deploy/systemd/any2s3.service") == unit("packaging/rpm/any2s3.service")

    def nginx(path):
        text = re.sub(r"#.*", "", (ROOT / path).read_text(encoding="utf-8"))
        return {" ".join(m.split()) for m in re.findall(r"^\s*((?:proxy_|ssl_protocols|client_max|add_header)[^;]*);", text, re.M)}

    assert nginx("deploy/nginx/any2s3.conf") == nginx("iso/ks.cfg")
