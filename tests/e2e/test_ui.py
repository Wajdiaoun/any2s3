"""Parcours complet dans un vrai navigateur : connexion, profil, test, copie, planning, administration.

Demande Playwright et Chrome/Chromium ; ignoré sinon. ANY2S3_UI_SHOTS=<dossier> enregistre des captures.
"""

from __future__ import annotations

import os
import re
import shutil
import socket
import threading
import time
from pathlib import Path

import pytest

from ..conftest import write_file

pw = pytest.importorskip("playwright.sync_api")
CHROME = shutil.which("google-chrome") or shutil.which("chromium") or shutil.which("chromium-browser")
STATIC = Path(__file__).resolve().parents[2] / "src" / "any2s3" / "web" / "static" / "index.html"
pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(not CHROME, reason="Chrome/Chromium introuvable"),
    pytest.mark.skipif(not STATIC.exists(), reason="interface non construite (npm run build dans web/)"),
]
SHOTS = os.environ.get("ANY2S3_UI_SHOTS")
PWD = "motdepasse-solide"


@pytest.fixture
def live_server(tmp_path, s3_endpoint, bucket):
    import uvicorn

    from any2s3.web.app import create_app
    from any2s3.web.store import ServerConfig, ServerDB

    state = tmp_path / "state"
    db = ServerDB(state / "server.db")
    db.add_user("alice", PWD, "admin")
    db.close()
    src = tmp_path / "racine" / "projets"
    for i in range(30):
        write_file(src / "docs" / f"f{i}.txt", 2000 + i, i)
    write_file(src / "video.bin", 9 * 1024 * 1024, 7)
    app = create_app(state, ServerConfig(browse_roots=[str(tmp_path / "racine")]))
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    while not server.started:
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}", src, s3_endpoint, bucket
    server.should_exit = True
    t.join(10)


def shot(page, name):
    if SHOTS:
        Path(SHOTS).mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(Path(SHOTS) / f"{name}.png"), full_page=True)


def test_full_journey(live_server, s3):
    base, src, endpoint, bucket = live_server
    with pw.sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME, args=["--no-sandbox"])
        page = browser.new_page(viewport={"width": 1440, "height": 900}, locale="fr-FR")
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: m.type == "error" and "Failed to load resource" not in m.text and errors.append(m.text))

        # connexion
        page.goto(base)
        fav = page.request.get(f"{base}/favicon.svg")
        assert fav.ok and "svg" in fav.headers["content-type"] and "#2F80ED" in fav.text()
        assert page.request.get(f"{base}/apple-touch-icon.png").ok
        assert page.locator("link[rel=icon]").get_attribute("href") == "/favicon.svg"
        page.get_by_label("Utilisateur").fill("alice")
        page.get_by_label("Mot de passe").fill("faux-mot-de-passe")
        page.get_by_role("button", name="Se connecter").click()
        pw.expect(page.get_by_role("alert")).to_contain_text("incorrect")
        shot(page, "01-connexion")
        page.get_by_label("Mot de passe").fill(PWD)
        page.get_by_role("button", name="Se connecter").click()
        pw.expect(page.get_by_role("heading", name="Tableau de bord")).to_be_visible()

        # nouveau profil, avec l'explorateur de répertoires
        page.get_by_role("link", name="Nouvelle tâche").click()
        page.get_by_label("Nom du profil").fill("projets")
        page.get_by_role("button", name="Parcourir").click()
        dialog = page.get_by_role("dialog")
        dialog.get_by_role("button", name=src.parent.as_posix()).click()
        dialog.get_by_role("button", name="projets").click()
        dialog.get_by_role("button", name="Choisir ce répertoire").click()
        pw.expect(page.get_by_label("Répertoire source (sur ce serveur)")).to_have_value(str(src))
        page.get_by_label("Ignorer les fichiers modifiés depuis moins de").fill("")
        from ..conftest import free_port

        page.get_by_label("Endpoint").fill(f"http://127.0.0.1:{free_port()}")   # d'abord une mauvaise adresse
        page.get_by_label("Bucket").fill(bucket)
        page.get_by_label("Préfixe").fill("ui/")
        page.get_by_label("Identifiants").select_option("env")
        page.get_by_label("Taille de part").fill("5MiB")
        page.get_by_label("Fichiers en parallèle").fill("0")
        page.get_by_role("button", name="Enregistrer").click()
        pw.expect(page.get_by_text("greater than or equal to 1")).to_be_visible()  # erreur sous le champ
        page.get_by_label("Fichiers en parallèle").fill("4")
        # nouveau profil : réglages avancés repliés, avec leur résumé ; ils s'ouvrent d'un clic
        pw.expect(page.get_by_label("Proxy HTTP(S)")).to_be_hidden()
        pw.expect(page.get_by_text("connexion directe, sans proxy")).to_be_visible()
        page.get_by_role("button", name="5. Dates, suivi et journal").click()
        page.get_by_label("Niveau du journal d'activité").select_option("files")
        pw.expect(page.get_by_label("Langue du journal")).to_have_value("")
        # test de connexion : port fermé, réponse en quelques secondes avec un conseil
        t0 = time.time()
        page.get_by_role("button", name="Tester").click()
        pw.expect(page.get_by_text("1 problème à corriger")).to_be_visible(timeout=15000)
        assert time.time() - t0 < 12
        pw.expect(page.locator("ul.probe li.fail")).to_contain_text("fermé")
        pw.expect(page.locator("ul.probe li.fail .advice")).to_contain_text("any2s3 lui-même")
        shot(page, "02a-test-echec")
        page.get_by_label("Endpoint").fill(endpoint)
        page.get_by_role("button", name="Relancer le test").click()
        pw.expect(page.get_by_text("Tout est prêt", exact=False)).to_be_visible(timeout=20000)
        assert page.locator("ul.probe li.fail").count() == 0, page.locator("ul.probe").inner_text()
        pw.expect(page.locator("ul.probe li.ok")).to_have_count(9)
        shot(page, "02-profil")

        # lancement de la copie
        page.goto(f"{base}/jobs/projets")
        page.get_by_role("button", name="Lancer").click()
        pw.expect(page.locator(".status").first).to_have_text("Terminée", timeout=60000)
        pw.expect(page.get_by_text("31 (", exact=False).first).to_be_visible()
        shot(page, "03-tache")
        keys = [o["Key"] for o in s3.list_objects_v2(Bucket=bucket, Prefix="ui/")["Contents"]]
        assert len(keys) == 31
        pw.expect(page.get_by_role("heading", name="Dernier lancement")).to_be_visible()

        # fichiers avec heure de copie, recherche
        page.get_by_role("tab", name="Fichiers").click()
        pw.expect(page.get_by_role("row", name="video.bin")).to_contain_text("copié")
        page.get_by_label("Rechercher dans les chemins").fill("f1")
        pw.expect(page.locator("table.t tbody tr")).to_have_count(11)   # f1, f10..f19
        pw.expect(page.get_by_text("11 fichiers trouvés")).to_be_visible()
        shot(page, "03b-fichiers")
        # chemin complet collé, répertoire, période, puis tout effacer
        page.get_by_label("Rechercher dans les chemins").fill(str(src / "docs" / "f12.txt"))
        pw.expect(page.locator("table.t tbody tr")).to_have_count(1)
        page.get_by_label("Rechercher dans les chemins").fill("")
        page.get_by_label("Limiter à un répertoire").fill("docs/")
        pw.expect(page.get_by_text("30 fichiers trouvés")).to_be_visible()
        page.get_by_label("Copié à partir du").fill("2099-01-01T00:00")
        pw.expect(page.get_by_text("Aucun fichier pour ce filtre.")).to_be_visible()
        page.get_by_role("button", name="Effacer les filtres").click()
        pw.expect(page.locator("table.t tbody tr")).to_have_count(31)
        # journal d'activité : une ligne par fichier (niveau « Détaillé »)
        page.get_by_role("tab", name="Journal d'activité").click()
        pw.expect(page.locator(".logview")).to_contain_text("copié : video.bin")
        pw.expect(page.locator(".logview")).to_contain_text("fin : terminé")
        assert page.locator(".logview > div").nth(1).bounding_box()["height"] < 40   # une ligne = une ligne
        shot(page, "03c-journal")
        # historique des lancements
        page.get_by_role("tab", name="Historique").click()
        page.get_by_role("button", name="Détail").first.click()
        pw.expect(page.get_by_text("Lancement du", exact=False)).to_be_visible()
        shot(page, "03d-historique")
        page.get_by_role("tab", name="Suivi").click()

        # destination modifiée après une copie : la question est posée
        prof = page.request.get(f"{base}/api/profiles/projets").json()
        prof["destination"]["prefix"] = "ui2/"
        assert page.request.put(f"{base}/api/profiles/projets", data=prof, headers={"X-Requested-With": "any2s3"}).ok
        page.reload()
        page.get_by_role("button", name="Lancer / reprendre").click()
        dlg = page.get_by_role("dialog")
        pw.expect(dlg).to_contain_text("31 fichiers (")
        pw.expect(dlg.locator("tr.changed")).to_contain_text("ui2/")
        assert dlg.get_by_role("button", name="Garder le suivi et lancer").count() == 0   # préfixe : pas proposé
        shot(page, "03e-destination-modifiee")
        dlg.get_by_role("button", name="Repartir de zéro et lancer").click()
        pw.expect(page.get_by_text("Suivi remis à zéro", exact=False)).to_be_visible()
        t0 = time.time()
        while s3.list_objects_v2(Bucket=bucket, Prefix="ui2/").get("KeyCount", 0) < 31:
            assert time.time() - t0 < 60
            time.sleep(0.3)
        pw.expect(page.locator(".status").first).to_have_text("Terminée", timeout=60000)

        # tableau de bord
        page.get_by_role("link", name="Tableau de bord").first.click()
        pw.expect(page.locator("tr.click", has_text="projets")).to_contain_text("Terminée")
        shot(page, "04-tableau-de-bord")

        # planning : une plage dessinée à la souris, puis enregistrée
        # accès par le menu « Planning », vue d'ensemble, puis le planning du profil
        page.get_by_role("link", name="Planning", exact=True).first.click()
        pw.expect(page.get_by_role("heading", name="Planning", exact=True)).to_be_visible()
        pw.expect(page.get_by_text("Aucune plage : la copie tourne en continu.")).to_be_visible()
        shot(page, "05a-planning-ensemble")
        page.get_by_role("link", name="Modifier le planning").click()
        pw.expect(page.get_by_role("heading", name="Planning de projets")).to_be_visible()
        col = page.get_by_label("Plages du Mar")
        box = col.bounding_box()
        page.mouse.move(box["x"] + box["width"] / 2, box["y"] + 8 * 20 + 2)
        page.mouse.down()
        page.mouse.move(box["x"] + box["width"] / 2, box["y"] + 19 * 20 + 2, steps=5)
        page.mouse.up()
        pw.expect(page.get_by_label("De", exact=True)).to_have_value("08:00")
        pw.expect(page.get_by_label("À", exact=True)).to_have_value("19:00")
        page.get_by_role("button", name="Enregistrer").click()
        pw.expect(page.get_by_text("Planning enregistré")).to_be_visible()
        # heure de fin simulée : 1 Tio à 200 Mio/s, bridé à 20 Mo/s le mardi en journée
        pw.expect(page.get_by_text("Fin : ", exact=False).first).not_to_contain_text("au-delà", timeout=5000)
        shot(page, "05-planning")
        prof = s3  # noqa: F841
        import yaml
        saved = yaml.safe_load(page.request.get(f"{base}/api/profiles/projets/export").text())
        assert saved["schedule"]["windows"] == [{"days": ["tue"], "from": "08:00", "to": "19:00", "rate": "20MB/s"}]
        page.get_by_role("link", name="Planning", exact=True).first.click()
        pw.expect(page.get_by_text("Mar 08:00–19:00 : 20MB/s")).to_be_visible()
        shot(page, "05b-planning-ensemble")

        # administration : un secret, jamais réaffiché
        page.get_by_role("link", name="Administration").click()
        page.get_by_role("tab", name="Secrets").click()
        page.get_by_label("Nom", exact=True).fill("s3-prod")
        page.get_by_label("Access key").fill("AKIA-TEST")
        page.get_by_label("Secret key").fill("TRES-SECRET")
        page.get_by_role("button", name="Enregistrer").click()
        pw.expect(page.get_by_role("row", name="ref:s3-prod")).to_be_visible()
        assert "TRES-SECRET" not in page.content()
        page.get_by_role("tab", name="Journal d'audit").click()
        pw.expect(page.get_by_text("secret enregistré")).to_be_visible()
        shot(page, "06-administration")

        # téléphone : le menu passe au-dessus, rien ne déborde
        page.set_viewport_size({"width": 390, "height": 844})
        page.goto(f"{base}/jobs/projets")
        pw.expect(page.get_by_role("heading", name="projets")).to_be_visible()
        overflow = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
        assert overflow <= 1, overflow
        shot(page, "07-telephone")

        assert not errors, errors
        browser.close()


def test_pause_resume_stop_from_ui(live_server):

    base, src, endpoint, bucket = live_server
    # assez long à 1 Mio/s pour que la copie soit encore en cours au moment de l'arrêt, même sur une machine lente
    write_file(src / "archive.bin", 40 * 1024 * 1024, 11)
    with pw.sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME, args=["--no-sandbox"])
        page = browser.new_page(viewport={"width": 1440, "height": 900}, locale="fr-FR")
        page.on("dialog", lambda d: d.accept())
        page.goto(base)
        page.get_by_label("Utilisateur").fill("alice")
        page.get_by_label("Mot de passe").fill(PWD)
        page.get_by_role("button", name="Se connecter").click()
        pw.expect(page.get_by_role("heading", name="Tableau de bord")).to_be_visible()
        body = {"source": {"path": str(src)},
                "destination": {"endpoint": endpoint, "bucket": bucket, "prefix": "lent/", "credentials": "env"},
                "copy": {"workers": 1, "part_concurrency": 1, "part_size": "5MiB", "multipart_threshold": "8MiB",
                         "memory_budget": "64MiB", "rate": "1MiB/s"}}
        r = page.request.put(f"{base}/api/profiles/lent", data=body, headers={"X-Requested-With": "any2s3"})
        assert r.ok, r.text()
        page.goto(f"{base}/jobs/lent")
        page.get_by_role("button", name="Lancer").click()
        pw.expect(page.get_by_role("button", name="Pause")).to_be_visible(timeout=15000)
        pw.expect(page.locator(".status").first).to_have_text("Bridée")
        pw.expect(page.locator("ul.activity")).to_contain_text("envoi", timeout=15000)
        pw.expect(page.locator(".stepper .now")).to_contain_text("Copie")
        pw.expect(page.get_by_text("Débit actuel")).to_be_visible()
        time.sleep(4)   # quelques points de courbe
        shot(page, "08-tache-en-cours")
        page.get_by_role("link", name="Tableau de bord").first.click()
        pw.expect(page.get_by_role("row", name="lent")).to_contain_text("copie :")
        shot(page, "09-tableau-de-bord-en-cours")
        page.goto(f"{base}/jobs/lent")
        page.get_by_role("button", name="Pause").click()
        pw.expect(page.locator(".status").first).to_have_text("En pause")
        shot(page, "08b-pause")
        page.get_by_role("button", name="Reprendre").click()
        pw.expect(page.locator(".status").first).to_have_text("Bridée")
        page.get_by_role("button", name="Arrêter").click()
        pw.expect(page.locator(".status").first).to_have_text("Interrompue", timeout=30000)
        # le fichier interrompu en plein envoi fait partie de ce qui reste
        # (les 30 petits fichiers sont copiés avant ou non, selon l'ordre du système de fichiers)
        total = page.get_by_label("Cumul")
        pw.expect(total).to_contain_text(re.compile(r"Restants\s*\d+\s\(49(,1)?\sMio\)"))
        copied, left = (int(re.search(rf"{k}\s*(\d+)", total.inner_text()).group(1)) for k in (r"\(tous lancements\)", "Restants"))
        assert copied + left == 32, total.inner_text()
        shot(page, "08c-arret-reprenable")
        browser.close()


def test_source_outage_from_ui(live_server):
    """Source qui disparaît pendant la copie : bandeau d'attente, reprise seule, coupure dans le bilan."""
    base, src, endpoint, bucket = live_server
    with pw.sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME, args=["--no-sandbox"])
        page = browser.new_page(viewport={"width": 1440, "height": 900}, locale="fr-FR")
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(base)
        page.get_by_label("Utilisateur").fill("alice")
        page.get_by_label("Mot de passe").fill(PWD)
        page.get_by_role("button", name="Se connecter").click()
        pw.expect(page.get_by_role("heading", name="Tableau de bord")).to_be_visible()
        body = {"source": {"path": str(src)},
                "destination": {"endpoint": endpoint, "bucket": bucket, "prefix": "coupure/", "credentials": "env"},
                "copy": {"workers": 1, "part_concurrency": 1, "part_size": "5MiB", "multipart_threshold": "8MiB",
                         "memory_budget": "64MiB", "rate": "2MiB/s"},
                "resilience": {"check_every": "1s"}}
        assert page.request.put(f"{base}/api/profiles/coupure", data=body, headers={"X-Requested-With": "any2s3"}).ok
        page.goto(f"{base}/profiles/coupure/edit")
        pw.expect(page.get_by_label("Si la source ne répond plus")).to_have_value("wait")
        pw.expect(page.get_by_label("Vérifier toutes les")).to_have_value("1s")
        page.goto(f"{base}/jobs/coupure")
        page.get_by_role("button", name="Lancer").click()
        pw.expect(page.locator("ul.activity")).to_contain_text("envoi", timeout=15000)
        away = src.parent / "ailleurs"
        os.rename(src, away)
        try:
            banner = page.get_by_role("alert").filter(has_text="ne répond plus")
            pw.expect(banner).to_contain_text("La source ne répond plus", timeout=15000)
            pw.expect(banner).to_contain_text("reprendra seule")
            pw.expect(page.locator(".status").first).to_have_text("Source indisponible")
            time.sleep(2)
            shot(page, "10-coupure-source")
        finally:
            os.rename(away, src)
        pw.expect(page.locator(".status").first).to_have_text("Terminée", timeout=90000)
        pw.expect(page.get_by_text("Coupures pendant ce lancement")).to_be_visible()
        shot(page, "11-coupure-bilan")
        assert not errors, errors
        browser.close()


def test_s3_source_from_ui(live_server, s3):
    """Profil « bucket S3 → bucket S3 » saisi dans le formulaire, testé, lancé, suivi."""
    base, _src, endpoint, bucket = live_server
    source_bucket = f"ancien-{int(time.time() * 1000) % 10**8}"
    s3.create_bucket(Bucket=source_bucket)
    for i in range(20):
        s3.put_object(Bucket=source_bucket, Key=f"data/dossier {i % 4}/objet-{i:02d}.bin", Body=os.urandom(3000 + i))
    s3.put_object(Bucket=source_bucket, Key="data/archives/gros.bin", Body=os.urandom(11 * 1024 * 1024),
                  ContentType="application/zip", Metadata={"mtime": "1600000000.000000000"})
    with pw.sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME, args=["--no-sandbox"])
        page = browser.new_page(viewport={"width": 1440, "height": 900}, locale="fr-FR")
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: m.type == "error" and "Failed to load resource" not in m.text and errors.append(m.text))
        page.goto(base)
        page.get_by_label("Utilisateur").fill("alice")
        page.get_by_label("Mot de passe").fill(PWD)
        page.get_by_role("button", name="Se connecter").click()
        pw.expect(page.get_by_role("heading", name="Tableau de bord")).to_be_visible()

        page.get_by_role("link", name="Nouvelle tâche").click()
        page.get_by_label("Nom du profil").fill("depuis-s3")
        page.get_by_role("radio", name="Stockage S3").check()
        pw.expect(page.get_by_label("Répertoire source (sur ce serveur)")).to_have_count(0)
        page.get_by_label("Endpoint du S3 source").fill(endpoint)
        page.get_by_label("Bucket source").fill(source_bucket)
        page.get_by_label("Préfixe source").fill("data")
        page.get_by_label("Identifiants de la source").select_option("env")
        page.get_by_label("Ignorer les objets modifiés depuis moins de").fill("")
        page.get_by_label("Endpoint", exact=True).fill(endpoint)
        page.get_by_label("Bucket", exact=True).fill(bucket)
        page.get_by_label("Préfixe", exact=True).fill("depuis-s3/")
        page.get_by_label("Identifiants", exact=True).select_option("env")
        page.get_by_label("Taille de part").fill("5MiB")
        page.get_by_role("button", name="Tester").click()
        pw.expect(page.get_by_text("Tout est prêt", exact=False)).to_be_visible(timeout=20000)
        first = page.locator("ul.probe li").first
        pw.expect(first).to_contain_text("Source : bucket S3 lisible")
        pw.expect(first).to_contain_text("lecture vérifiée")
        shot(page, "12-profil-source-s3")

        # le profil enregistré est bien une source S3, relu tel quel
        page.reload()
        pw.expect(page.get_by_role("radio", name="Stockage S3")).to_be_checked()
        pw.expect(page.get_by_label("Bucket source")).to_have_value(source_bucket)
        pw.expect(page.get_by_label("Préfixe source")).to_have_value("data/")

        page.goto(f"{base}/jobs/depuis-s3")
        pw.expect(page.get_by_text(f"s3://{source_bucket}/data/", exact=False).first).to_be_visible()
        page.get_by_role("button", name="Lancer").click()
        pw.expect(page.locator(".status").first).to_have_text("Terminée", timeout=60000)
        pw.expect(page.get_by_text("21 (", exact=False).first).to_be_visible()
        page.get_by_role("tab", name="Fichiers").click()
        pw.expect(page.get_by_role("row", name="archives/gros.bin")).to_contain_text("copié")
        shot(page, "13-tache-source-s3")
        objs = s3.list_objects_v2(Bucket=bucket, Prefix="depuis-s3/")["Contents"]
        assert len(objs) == 21
        head = s3.head_object(Bucket=bucket, Key="depuis-s3/archives/gros.bin")
        assert head["ContentType"] == "application/zip" and head["Metadata"]["mtime"] == "1600000000.000000000"

        page.goto(f"{base}/profiles")
        pw.expect(page.get_by_role("row", name="depuis-s3")).to_contain_text(f"s3://{source_bucket}/data/")
        assert not errors, errors
        browser.close()


def test_failed_file_sheet_and_log_search(live_server, monkeypatch):
    """Fichier illisible : fiche avec historique et explication, test de lecture, recherche dans tous les
    lancements."""
    import errno

    from any2s3.core import sources as S

    base, src, endpoint, bucket = live_server
    bad = src / "docs" / "secret.pdf"
    write_file(bad, 4000, 3)
    real_open = os.open

    def fake_open(p, flags, *a, **kw):
        if os.fsdecode(p) == str(bad):
            raise PermissionError(errno.EACCES, "Permission denied", str(bad))
        return real_open(p, flags, *a, **kw)

    monkeypatch.setattr(S.os, "open", fake_open)
    with pw.sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME, args=["--no-sandbox"])
        page = browser.new_page(viewport={"width": 1440, "height": 900}, locale="fr-FR")
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: m.type == "error" and "Failed to load resource" not in m.text and errors.append(m.text))
        page.goto(base)
        page.get_by_label("Utilisateur").fill("alice")
        page.get_by_label("Mot de passe").fill(PWD)
        page.get_by_role("button", name="Se connecter").click()
        pw.expect(page.get_by_role("heading", name="Tableau de bord")).to_be_visible()
        body = {"source": {"path": str(src)},
                "destination": {"endpoint": endpoint, "bucket": bucket, "prefix": "fiche/", "credentials": "env"},
                "copy": {"part_size": "5MiB", "multipart_threshold": "8MiB", "memory_budget": "64MiB"},
                "logs": {"level": "files"}}
        assert page.request.put(f"{base}/api/profiles/fiche", data=body, headers={"X-Requested-With": "any2s3"}).ok
        page.goto(f"{base}/jobs/fiche")
        page.get_by_role("button", name="Lancer").click()
        pw.expect(page.locator(".status").first).to_have_text("Échecs", timeout=60000)   # terminée, 1 fichier en échec

        page.get_by_role("tab", name="Fichiers").click()
        page.get_by_role("button", name="En échec").click()
        page.get_by_role("button", name="docs/secret.pdf").click()
        dialog = page.get_by_role("dialog", name="Fiche du fichier")
        pw.expect(dialog).to_contain_text("Lecture refusée au compte du service")
        pw.expect(dialog).to_contain_text("setfacl -m u:")
        pw.expect(dialog.get_by_role("row").filter(has_text="EACCES").first).to_contain_text("Échec")
        dialog.get_by_role("button", name="Tester la lecture").click()
        pw.expect(dialog).to_contain_text("Test de lecture en échec")
        pw.expect(dialog.locator("ul.probe li.fail")).to_contain_text("Ouverture en lecture")
        shot(page, "14-fiche-fichier")
        page.keyboard.press("Escape")
        pw.expect(dialog).to_have_count(0)

        page.get_by_role("tab", name="Journal d'activité").click()
        page.get_by_label("Lancement").select_option("*")
        page.get_by_label("Rechercher dans le journal").fill("secret.pdf")
        pw.expect(page.locator(".logview")).not_to_contain_text("copié : docs/f1")   # filtre appliqué
        pw.expect(page.locator(".logview > div")).to_have_count(2)            # 2 échecs : copie, puis nouvelle passe
        pw.expect(page.locator(".logview")).to_contain_text("docs/secret.pdf : lecture source : Permission denied")
        pw.expect(page.get_by_role("link", name="Exporter le résultat")).to_be_visible()
        export = page.request.get(f"{base}/api/jobs/fiche/log/search.txt?q=secret.pdf").text()
        assert export.count("Permission denied") == 2, export
        shot(page, "15-recherche-journaux")
        assert not errors, errors
        browser.close()


# mots qui trahissent un texte resté en français sur une page anglaise
import re as _re
_FRENCH = _re.compile(r"[àâçéèêëîïôùûœ«»]|\b(le|la|les|des|du|une|fichiers?|tâches?|copiés?|échecs?|lancements?|"
                      r"journal|réglages|planning|aucun|aucune|enregistrer|modifier|supprimer|reprise|débit)\b", _re.I)


def _no_french(page, where):
    text = page.locator("body").inner_text().replace("Français", "")   # le choix de langue
    found = sorted({m.group(0) for m in _FRENCH.finditer(text)})
    assert not found, f"{where} : textes en français {found}\n{text[:1500]}"


def test_english_interface_and_language_choice(live_server):
    """Navigateur en anglais : toute l'interface en anglais, messages du serveur compris ; le choix de
    langue est enregistré pour le compte et revient à la connexion suivante, quel que soit le navigateur."""
    base, src, endpoint, bucket = live_server
    with pw.sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME, args=["--no-sandbox"])
        page = browser.new_page(viewport={"width": 1440, "height": 900}, locale="en-US")
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("dialog", lambda d: d.accept())
        page.goto(base)
        pw.expect(page.get_by_role("button", name="Sign in")).to_be_visible()
        assert page.locator("html").get_attribute("lang") == "en"
        page.get_by_label("User").fill("alice")
        page.get_by_label("Password").fill("wrong-password")
        page.get_by_role("button", name="Sign in").click()
        pw.expect(page.get_by_role("alert")).to_have_text("wrong user name or password")
        shot(page, "en-00-wrong-password")
        page.get_by_label("Password").fill(PWD)
        page.get_by_role("button", name="Sign in").click()
        pw.expect(page.get_by_role("heading", name="Dashboard")).to_be_visible()
        _no_french(page, "dashboard")
        me = page.request.get(f"{base}/api/auth/me").json()
        assert me["lang"] == "en"          # la langue de la page est enregistrée pour le compte

        # nouveau profil : formulaire, validation et test de connexion en anglais
        page.get_by_role("link", name="New task").click()
        pw.expect(page.get_by_role("heading", name="New profile")).to_be_visible()
        _no_french(page, "new profile")
        page.get_by_label("Profile name").fill("docs")
        page.get_by_label("Source directory (on this server)").fill(str(src))
        page.get_by_label("Skip files modified less than").fill("")
        page.get_by_label("Endpoint").fill(endpoint)
        page.get_by_label("Bucket").fill(bucket)
        page.get_by_label("Prefix").fill("en/")
        page.get_by_label("Credentials", exact=True).select_option("env")
        page.get_by_label("Part size").fill("1MiB")
        page.get_by_role("button", name="Save").click()
        pw.expect(page.get_by_text("part_size must be at least 5MiB")).to_be_visible()
        page.get_by_label("Part size").fill("5MiB")
        page.get_by_role("button", name="3. Network").click()
        pw.expect(page.get_by_label("HTTP(S) proxy")).to_be_visible()
        page.get_by_role("button", name="5. Dates, tracking and log").click()
        page.get_by_label("Log language").select_option("en")
        page.get_by_role("button", name="Test").click()
        pw.expect(page.get_by_text("All set", exact=False)).to_be_visible(timeout=20000)
        pw.expect(page.locator("ul.probe")).to_contain_text("Bucket access (read)")
        shot(page, "en-01-profile-test")
        _no_french(page, "profile test")
        assert page.request.get(f"{base}/api/profiles/docs").json()["logs"]["lang"] == "en"

        # copie, suivi, fichiers, journal, historique
        page.goto(f"{base}/jobs/docs")
        page.get_by_role("button", name="Start").click()
        pw.expect(page.locator(".status").first).to_have_text("Completed", timeout=60000)
        pw.expect(page.get_by_text("Copied (all runs)")).to_be_visible()
        assert _re.search(r"\d+(\.\d+)?\s(KiB|MiB)", page.locator("body").inner_text())   # unités anglaises
        _no_french(page, "job summary")
        page.get_by_role("tab", name="Files").click()
        pw.expect(page.get_by_role("button", name="video.bin")).to_be_visible()
        _no_french(page, "files tab")
        page.get_by_role("button", name="video.bin").click()
        pw.expect(page.get_by_role("dialog")).to_contain_text("File sheet")
        _no_french(page, "file sheet")
        shot(page, "en-02-file-sheet")
        page.get_by_role("dialog").get_by_role("button", name="Close").first.click()
        page.get_by_role("tab", name="Activity log").click()
        pw.expect(page.locator(".logview")).to_contain_text("end: finished", timeout=10000)
        _no_french(page, "activity log")
        page.get_by_role("tab", name="History").click()
        pw.expect(page.get_by_role("heading", name="Runs")).to_be_visible()
        _no_french(page, "history")
        for path, title in (("/profiles/docs/planning", "Schedule of docs"), ("/planning", "Schedule"),
                            ("/profiles", "Profiles and tasks"), ("/admin", "Administration")):
            page.goto(base + path)
            pw.expect(page.get_by_role("heading", name=title, exact=True)).to_be_visible()
            _no_french(page, path)

        # retour au français depuis le menu : enregistré pour le compte
        page.get_by_label("Language").select_option("fr")
        pw.expect(page.get_by_role("heading", name="Administration")).to_be_visible()
        pw.expect(page.get_by_role("tab", name="Utilisateurs")).to_be_visible()
        assert page.request.get(f"{base}/api/auth/me").json()["lang"] == "fr"
        # un autre navigateur en anglais : la langue du compte l'emporte
        other = browser.new_page(locale="en-US")
        other.goto(base)
        other.get_by_label("User").fill("alice")
        other.get_by_label("Password").fill(PWD)
        other.get_by_role("button", name="Sign in").click()
        pw.expect(other.get_by_role("heading", name="Tableau de bord")).to_be_visible()
        assert not errors, errors
        browser.close()


def test_phone_layout(live_server):
    """Téléphone : barre du haut compacte avec bouton de menu, onglets qui défilent, graphique lisible."""
    base, src, endpoint, bucket = live_server
    with pw.sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME, args=["--no-sandbox"])
        page = browser.new_page(viewport={"width": 390, "height": 844}, locale="fr-FR", is_mobile=True, has_touch=True)
        page.goto(base)
        page.get_by_label("Utilisateur").fill("alice")
        page.get_by_label("Mot de passe").fill(PWD)
        page.get_by_role("button", name="Se connecter").click()
        pw.expect(page.get_by_role("heading", name="Tableau de bord")).to_be_visible()
        bar = page.locator("nav.side").bounding_box()
        assert bar["height"] < 80, bar                      # barre compacte, pas tout le menu
        link = page.get_by_role("link", name="Profils et tâches")
        pw.expect(link).to_be_hidden()
        page.get_by_role("button", name="Menu").click()
        pw.expect(link).to_be_visible()
        link.click()
        pw.expect(page.get_by_role("heading", name="Profils et tâches")).to_be_visible()
        pw.expect(link).to_be_hidden()                      # le menu se referme après un choix

        body = {"source": {"path": str(src)},
                "destination": {"endpoint": endpoint, "bucket": bucket, "prefix": "tel/", "credentials": "env"},
                "copy": {"workers": 1, "part_size": "5MiB", "multipart_threshold": "8MiB", "memory_budget": "64MiB",
                         "rate": "2MiB/s"}}
        assert page.request.put(f"{base}/api/profiles/tel", data=body, headers={"X-Requested-With": "any2s3"}).ok
        page.goto(f"{base}/jobs/tel")
        page.get_by_role("button", name="Lancer").click()
        pw.expect(page.locator(".chart svg text").first).to_be_visible(timeout=20000)
        time.sleep(3)
        heights = [b["height"] for b in (t.bounding_box() for t in page.locator(".chart svg text").all()) if b]
        assert heights and min(heights) >= 10, heights      # texte du graphique lisible (11 px)
        tabs = page.locator(".tabs")
        assert tabs.evaluate("e => getComputedStyle(e).overflowX") == "auto"
        assert page.evaluate("document.documentElement.scrollWidth") <= 392   # rien ne déborde de l'écran
        shot(page, "20-telephone-tache")
        browser.close()


def _signed_in(p, base, **ctx):
    browser = p.chromium.launch(executable_path=CHROME, args=["--no-sandbox"])
    page = browser.new_page(viewport={"width": 1440, "height": 900}, **{"locale": "fr-FR", **ctx})
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(base)
    page.locator("#u").fill("alice")
    page.locator("#p").fill(PWD)
    page.locator("form button.primary").click()
    pw.expect(page.locator(".side")).to_be_visible()
    return browser, page, errors


def test_supervision_screens(live_server, s3, tmp_path):
    """Graphiques d'entreprise : ce que l'écran montre et exporte = ce que contient le bucket."""
    base, src, endpoint, bucket = live_server
    body = {"source": {"path": str(src)},
            "destination": {"endpoint": endpoint, "bucket": bucket, "prefix": "sup/", "credentials": "env"},
            "copy": {"workers": 2, "part_size": "5MiB", "multipart_threshold": "8MiB", "memory_budget": "64MiB",
                     "rate": "1500KiB/s"}}
    h = {"X-Requested-With": "any2s3"}
    with pw.sync_playwright() as p:
        browser, page, errors = _signed_in(p, base)
        assert page.request.put(f"{base}/api/profiles/sup", data=body, headers=h).ok
        page.goto(f"{base}/jobs/sup")
        page.get_by_role("button", name="Lancer").click()
        # en direct : la limite de débit est désignée pendant la copie, pas seulement à la fin
        pw.expect(page.get_by_text("La limite de débit freine la copie")).to_be_visible(timeout=15000)
        shot(page, "34-frein-en-direct")
        pw.expect(page.locator(".status").first).to_have_text("Terminée", timeout=60000)
        total = sum(o["Size"] for o in s3.list_objects_v2(Bucket=bucket, Prefix="sup/")["Contents"])
        assert total == sum(f.stat().st_size for f in src.rglob("*") if f.is_file())

        # courbe : l'export CSV intégré redonne le volume copié
        with page.expect_download() as d:
            page.get_by_role("button", name="CSV").click()
        rows = [r.split(";") for r in Path(d.value.path()).read_text("utf-8-sig").splitlines()]
        assert rows[0][0] == "Heure" and rows[0][2] == "Débit (o/s)"
        assert abs(sum(float(r[1]) * float(r[2]) for r in rows[1:]) - total) < total * 0.02
        with page.expect_download() as d:
            page.get_by_role("button", name="Image PNG").click()
        png = Path(d.value.path()).read_bytes()
        assert png[:8] == b"\x89PNG\r\n\x1a\n" and len(png) > 8000
        page.get_by_role("button", name="Valeurs", exact=True).click()
        assert page.locator(".chart-table tbody tr").count() == len(rows) - 1

        # agrandir une période à la souris, puis revenir
        box = page.locator(".chart .plot").bounding_box()
        y = box["y"] + 60
        page.mouse.move(box["x"] + box["width"] * 0.3, y)
        page.mouse.down()
        page.mouse.move(box["x"] + box["width"] * 0.7, y, steps=6)
        page.mouse.up()
        pw.expect(page.get_by_text("Volume (période agrandie)")).to_be_visible()
        shot(page, "33-zoom-debit")
        assert page.locator(".chart-table tbody tr").count() < len(rows) - 1
        page.get_by_role("button", name="Voir toute la durée").click()
        assert page.locator(".chart-table tbody tr").count() == len(rows) - 1

        # analyse
        page.get_by_role("tab", name="Analyse").click()
        pw.expect(page.get_by_role("heading", name="Périmètre de la migration")).to_be_visible(timeout=15000)
        assert "vue=analyse" in page.url
        docs = page.locator("tr", has=page.get_by_role("rowheader", name="docs", exact=True))
        pw.expect(docs).to_contain_text("30")
        pw.expect(docs).to_contain_text("100 %")
        page.get_by_role("button", name="video.bin").click()          # fiche ouverte depuis l'analyse
        pw.expect(page.get_by_role("dialog")).to_contain_text("video.bin")
        page.get_by_role("dialog").get_by_role("button", name="Fermer").first.click()
        shot(page, "30-analyse")

        # rapport imprimable
        page.get_by_role("link", name="Rapport").click()
        pw.expect(page.get_by_role("heading", name="Rapport de migration : sup")).to_be_visible(timeout=15000)
        pw.expect(page.get_by_role("heading", name="Migration complète")).to_be_visible()
        pw.expect(page.get_by_text("Contrôle d'intégrité")).to_be_visible()
        page.emulate_media(media="print")
        assert not page.locator(".side").is_visible() and not page.locator(".no-print").first.is_visible()
        page.emulate_media(media="screen")
        shot(page, "31-rapport")

        # deuxième lancement : comparaison dans l'historique, détail en cliquant une barre
        page.goto(f"{base}/jobs/sup")
        page.get_by_role("button", name="Lancer / reprendre").click()
        for _ in range(100):
            if len(page.request.get(f"{base}/api/jobs/sup/runs").json()) == 2:
                break
            time.sleep(0.2)
        page.get_by_role("tab", name="Historique").click()
        pw.expect(page.get_by_role("heading", name="Comparaison des lancements")).to_be_visible()
        page.locator(".runs-compare svg g").first.click()
        pw.expect(page.get_by_text("Lancement du", exact=False)).to_be_visible()

        # tableau de bord : activité, derniers lancements, serveur
        page.goto(base)
        pw.expect(page.get_by_role("heading", name="Activité")).to_be_visible()
        api = page.request.get(f"{base}/api/overview?period=6h").json()
        assert api["totals"]["bytes"] == total and api["runs"]["completed"] == 2
        page.get_by_role("button", name="6 h", exact=True).click()
        with page.expect_download() as d:
            page.locator("section", has=page.get_by_role("heading", name="Activité")).get_by_role("button", name="CSV").click()
        out = [r.split(";") for r in Path(d.value.path()).read_text("utf-8-sig").splitlines()]
        assert out[0][-1] == "Total (octets)" and sum(int(r[-1]) for r in out[1:]) == total and len(out) == 73
        pw.expect(page.get_by_role("heading", name="Derniers lancements terminés")).to_be_visible()
        pw.expect(page.get_by_role("heading", name="Serveur any2s3")).to_be_visible()
        for period in ("24 h", "7 jours", "30 jours", "90 jours"):
            page.get_by_role("button", name=period, exact=True).click()
            pw.expect(page.locator(".chart .hit").first).to_be_attached()
        page.get_by_role("button", name="Fichiers", exact=True).click()
        shot(page, "32-tableau-de-bord")
        # la ligne entière d'une tâche est cliquable
        page.locator("tr.click td").nth(1).click()
        pw.expect(page.get_by_role("heading", name="sup", exact=True)).to_be_visible()
        assert not errors, errors
        browser.close()


def test_supervision_in_english(live_server):
    base, src, endpoint, bucket = live_server
    body = {"source": {"path": str(src)}, "logs": {"lang": "en"},
            "destination": {"endpoint": endpoint, "bucket": bucket, "prefix": "sup-en/", "credentials": "env"}}
    with pw.sync_playwright() as p:
        browser, page, errors = _signed_in(p, base, locale="en-US")
        h = {"X-Requested-With": "any2s3"}
        assert page.request.put(f"{base}/api/profiles/reports", data=body, headers=h).ok
        assert page.request.post(f"{base}/api/jobs/reports/start", data={}, headers=h).ok
        page.goto(f"{base}/jobs/reports?vue=analyse")
        pw.expect(page.get_by_role("heading", name="Migration scope")).to_be_visible(timeout=20000)
        pw.expect(page.locator(".status").first).to_have_text("Completed", timeout=60000)
        # tâche terminée : l'analyse affichée est celle de la fin, pas une prise en cours de copie
        pw.expect(page.get_by_text("9.06 MiB · 31 files")).to_be_visible(timeout=15000)
        _no_french(page, "analyse")
        shot(page, "en-03-analysis")
        page.get_by_role("link", name="Report", exact=True).click()
        pw.expect(page.get_by_role("heading", name="Migration complete")).to_be_visible(timeout=15000)
        _no_french(page, "rapport")
        shot(page, "en-04-report")
        page.goto(base)
        pw.expect(page.get_by_role("heading", name="any2s3 server")).to_be_visible()
        time.sleep(3)
        _no_french(page, "tableau de bord")
        shot(page, "en-05-dashboard")
        assert not errors, errors
        browser.close()
