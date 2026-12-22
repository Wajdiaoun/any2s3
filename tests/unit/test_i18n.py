"""Traduction : catalogue anglais complet, choix de la langue (requête, tâche, commande)."""

from __future__ import annotations

import ast
import re
import string
import threading
from pathlib import Path

import pytest

from any2s3 import i18n
from any2s3.i18n.en import EN

SAME = {"{src} · access key {key}"}   # identiques dans les deux langues
SRC = Path(__file__).resolve().parents[2] / "src" / "any2s3"


def _texts() -> dict[str, str]:
    """Chaque texte littéral passé à tr(), N_() ou _() dans le code -> son emplacement."""
    found: dict[str, str] = {}
    for path in sorted(SRC.rglob("*.py")):
        if "i18n" in path.parts:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and getattr(node.func, "id", None) in ("tr", "N_", "_") and node.args:
                arg = node.args[0]
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    found.setdefault(arg.value, f"{path.relative_to(SRC)}:{node.lineno}")
    return found


def _fields(text: str) -> list[str]:
    return sorted({f for _, f, _, _ in string.Formatter().parse(text) if f is not None})


def _percent(text: str) -> list[str]:
    return sorted(re.findall(r"%[-0-9.]*[sdfr]", text.replace("%%", "")))


def test_every_text_has_an_english_translation():
    texts = _texts()
    assert len(texts) > 400
    missing = [f"{where}: {t[:70]!r}" for t, where in texts.items() if t not in EN]
    assert not missing, "textes sans traduction anglaise :\n" + "\n".join(missing)


def test_translations_keep_placeholders():
    bad = []
    for fr, en in EN.items():
        if _fields(fr) != _fields(en):
            bad.append(f"{{}} {fr[:60]!r}: {_fields(fr)} != {_fields(en)}")
        if _percent(fr) != _percent(en) and "%(default)s" not in fr:
            bad.append(f"% {fr[:60]!r}: {_percent(fr)} != {_percent(en)}")
        if en == "" or (en == fr and len(fr) > 12 and fr not in SAME):
            bad.append(f"non traduit : {fr[:60]!r}")
    assert not bad, "\n".join(bad)


def test_catalog_has_no_duplicate_keys():
    tree = ast.parse((SRC / "i18n" / "en.py").read_text(encoding="utf-8"))
    keys = [k.value for k in tree.body[-1].value.keys]
    assert len(keys) == len(set(keys)), sorted({k for k in keys if keys.count(k) > 1})


def test_no_unused_catalog_entries():
    unused = sorted(set(EN) - set(_texts()))
    assert not unused, "entrées du catalogue qui ne servent plus :\n" + "\n".join(u[:80] for u in unused)


def test_normalize():
    assert i18n.normalize("en-US,en;q=0.9,fr;q=0.8") == "en"
    assert i18n.normalize("fr-FR") == "fr"
    assert i18n.normalize("de-DE,en;q=0.5") == "en"
    assert i18n.normalize("C.UTF-8") is None
    assert i18n.normalize("en_GB.UTF-8") == "en"
    assert i18n.normalize("") is None and i18n.normalize(None) is None


def test_tr_formats_only_with_arguments():
    assert i18n.tr("{n} fichier(s)") == "{n} fichier(s)"
    assert i18n.tr("{n} problème(s) à corriger", n=2) == "2 problème(s) à corriger"
    token = i18n.set_request_lang("en")
    try:
        assert i18n.tr("{n} problème(s) à corriger", n=2) == "2 problem(s) to fix"
        assert i18n.tr("texte absent du catalogue") == "texte absent du catalogue"
    finally:
        i18n.reset_request_lang(token)
    assert i18n.tr("illimité") == "illimité"


def test_thread_prefix_and_request_language(monkeypatch):
    monkeypatch.delenv("ANY2S3_LANG", raising=False)
    seen = {}
    i18n.bind_thread_prefix("projetA:", "en")
    try:
        def work(key):
            seen[key] = i18n.tr("illimité")

        t = threading.Thread(target=work, args=("tache",), name="projetA:worker-0")
        t.start(); t.join()
        t = threading.Thread(target=work, args=("autre",), name="projetB:worker-0")
        t.start(); t.join()
        # un fil lancé depuis une requête en anglais garde sa langue grâce à carry()
        token = i18n.set_request_lang("en")
        try:
            t = threading.Thread(target=i18n.carry(work), args=("requete",), name="projetB:test")
        finally:
            i18n.reset_request_lang(token)
        t.start(); t.join()
    finally:
        i18n.unbind_thread_prefix("projetA:")
    assert seen == {"tache": "unlimited", "autre": "illimité", "requete": "unlimited"}


def test_default_language(monkeypatch):
    monkeypatch.setenv("LANG", "en_US.UTF-8")
    assert i18n.system_lang() == "en"
    assert i18n.default_lang() == "fr"          # le service ne suit pas LANG
    monkeypatch.setenv("ANY2S3_LANG", "en")
    assert i18n.default_lang() == "en"
    monkeypatch.setenv("ANY2S3_LANG", "fr")
    assert i18n.system_lang() == "fr"           # ANY2S3_LANG passe avant LANG


def test_cli_follows_session_language(monkeypatch, capsys, tmp_path):
    from any2s3 import cli
    monkeypatch.setenv("LANG", "en_US.UTF-8")
    out = tmp_path / "p.yaml"
    assert cli.main(["--state-dir", str(tmp_path), "profile", "init", "essai", "-o", str(out)]) == 0
    assert "profile written" in capsys.readouterr().out
    assert "# files in parallel" in out.read_text()
    monkeypatch.setenv("ANY2S3_LANG", "fr")
    out2 = tmp_path / "p2.yaml"
    assert cli.main(["--state-dir", str(tmp_path), "profile", "init", "essai", "-o", str(out2)]) == 0
    assert "profil écrit" in capsys.readouterr().out
    assert "# fichiers en parallèle" in out2.read_text()


@pytest.mark.parametrize("lang,title", [("fr", "Fichier disparu depuis le scan"), ("en", "File gone since the scan")])
def test_diagnosis_recognizes_messages_in_both_languages(lang, title):
    from any2s3.core.diagnose import explain
    token = i18n.set_request_lang(lang)
    try:
        assert explain(None, "objet source introuvable (supprimé depuis le scan ?) : a")["title"] == title
        assert explain(None, "source object not found (deleted since the scan?): a")["title"] == title
        for msg in ("fichier modifié pendant la copie", "file modified during the copy"):
            assert explain(None, msg)["title"] == i18n.tr("Fichier modifié pendant sa copie")
        for msg in ("nom de fichier non UTF-8 : x", "file name not utf-8: x"):
            assert "UTF-8" in explain(None, msg)["title"]
        for msg in ("lien symbolique ignoré", "symbolic link skipped (follow_symlinks: false)"):
            assert explain(None, msg)["title"] == i18n.tr("Lien symbolique ignoré")
    finally:
        i18n.reset_request_lang(token)


# ---------------------------------------------------------------- interface web
WEB = Path(__file__).resolve().parents[2] / "web" / "src"


def _web_texts() -> dict[str, str]:
    import json
    found: dict[str, str] = {}
    for path in sorted(WEB.rglob("*.ts*")):
        if path.name == "i18n.ts":
            continue
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"(?<![\w.])t\(\s*['`]", text), f"{path.name} : t() doit recevoir un texte entre guillemets doubles"
        for m in re.finditer(r'(?<![\w.])t\(\s*"((?:[^"\\]|\\.)*)"', text):
            found.setdefault(json.loads(f'"{m.group(1)}"'), f"{path.relative_to(WEB)}:{text[:m.start()].count(chr(10)) + 1}")
    return found


@pytest.mark.skipif(not WEB.exists(), reason="sources de l'interface absentes")
def test_web_catalog_is_complete_and_consistent():
    import json
    en = json.loads((WEB / "i18n.en.json").read_text(encoding="utf-8"))
    texts = _web_texts()
    assert len(texts) > 500
    missing = [f"{w}: {t[:70]!r}" for t, w in texts.items() if t not in en]
    assert not missing, "textes de l'interface sans traduction :\n" + "\n".join(missing)
    unused = sorted(set(en) - set(texts))
    assert not unused, "entrées inutilisées :\n" + "\n".join(unused)
    bad = [k for k, v in en.items() if _fields(k) != _fields(v) or not v.strip()]
    assert not bad, bad
