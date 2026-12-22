#!/usr/bin/env python3
"""Construit la documentation illustrée et le site public (GitHub Pages, dossier docs/).

    python3 scripts/docs/build.py                     # pages seulement (demande le module « markdown »)
    python3 scripts/docs/build.py --shots DOSSIER     # reprend aussi les captures, prises par les vrais tests :
        ANY2S3_UI_SHOTS=DOSSIER python3 -m pytest tests/e2e -k disque --basetemp=/srv/any2s3-tests

Ne pas modifier à la main : docs/CAS-DE-TEST.md, docs/TEST-CASES.md, docs/**/*.html, docs/sitemap.xml.
"""
from __future__ import annotations

import argparse
import html
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from cases import CASES, E2E, SYSTEM  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "docs"
IMG = DOCS / "images" / "tests"
REPO = "https://github.com/Wajdiaoun/any2s3"
SITE = "https://wajdiaoun.github.io/any2s3/"
GOOGLE = "a0djEuIIWuj_zZMW31E00WY62E8RuHqifqbpiFYOrpE"   # Google Search Console : à garder, sinon le site n'est plus validé
esc = html.escape

# page -> (chemin anglais, chemin français)
PAGES = {
    "home": ("", "fr/"),
    "guide": ("migrate-nfs-to-s3.html", "fr/migrer-nfs-vers-s3.html"),
    "tests": ("test-cases.html", "fr/cas-de-test.html"),
    "compare": ("nfs-to-s3-tools.html", "fr/outils-nfs-vers-s3.html"),
}
META = {
    "en": {
        "home": ("NFS to S3 migration tool, free and open source | any2s3",
                 "Migrate a NAS, an NFS share or an S3 bucket to S3 storage (Scality, MinIO, Ceph, AWS): live progress, "
                 "end time, resume after an outage, integrity checks."),
        "guide": ("How to migrate NFS files to S3 storage, step by step | any2s3",
                  "Move an NFS share to an S3 bucket: read-only mount, connection test, dry run, bandwidth limits, "
                  "handling failures, final pass and switch."),
        "tests": ("any2s3 test cases, with screenshots",
                  f"{len(CASES)} automated test cases of the any2s3 S3 migration tool, with screenshots taken during the tests: "
                  "outages, resume, rate limits, unreadable files, reports."),
        "compare": ("NFS to S3 migration tools compared: rclone, DataSync, Datadobi",
                    "Which tool to migrate NFS or S3 data to S3 storage? any2s3, rclone, mc, s5cmd, AWS DataSync, "
                    "Datadobi and Komprise compared, limits included."),
    },
    "fr": {
        "home": ("Outil de migration NFS vers S3, gratuit et open source | any2s3",
                 "Migrer un NAS, un partage NFS ou un bucket vers un stockage S3 (Scality, MinIO, Ceph, AWS) : avancement en "
                 "direct, date de fin, reprise après coupure, intégrité."),
        "guide": ("Migrer des fichiers NFS vers S3, étape par étape | any2s3",
                  "Déplacer un partage NFS vers un bucket S3 : montage en lecture seule, test de connexion, simulation, "
                  "limite de débit, échecs, dernière passe et bascule."),
        "tests": ("Cas de test de any2s3, avec captures d'écran",
                  f"{len(CASES)} cas de test automatiques de l'outil de migration S3 any2s3, avec leurs captures : "
                  "coupures, reprise, limite de débit, fichiers illisibles, rapport."),
        "compare": ("Outils de migration NFS vers S3 : rclone, DataSync, Datadobi",
                    "Quel outil pour migrer des données NFS ou S3 vers un stockage S3 ? any2s3, rclone, mc, s5cmd, "
                    "AWS DataSync, Datadobi et Komprise comparés, limites comprises."),
    },
}
T = {
    "en": dict(nav={"guide": "Guide", "tests": "Test cases", "compare": "Comparison"}, download="Download", other="Français",
               goal="Goal", steps="Steps", expected="Checked automatically", test="Test", contents="Contents",
               screen_fr="Screen shown in French: this test runs in French. The interface also exists in English.",
               skip="Skip to content", foot="MIT license. Source code, releases and issues on"),
    "fr": dict(nav={"guide": "Guide", "tests": "Cas de test", "compare": "Comparatif"}, download="Télécharger", other="English",
               goal="But", steps="Étapes", expected="Vérifié automatiquement", test="Test", contents="Sommaire",
               screen_fr="", skip="Aller au contenu", foot="Licence MIT. Code source, versions et signalements sur"),
}
# questions posées pendant une migration -> réponse ; {guide}, {compare} : liens
ASK = {
    "en": [
        ("How far along is the migration, and when will it end?",
         "The task page shows the percentage, the current rate, the files in progress and the estimated end, schedule included. "
         "It also names what limits the copy: source, network, S3 or rate limit."),
        ("What happens if the network, the NAS or the server goes down?",
         "The copy resumes at the first missing part, by itself if you choose so. Parts already confirmed by S3 are not sent again."),
        ("How do I check that every file arrived intact?",
         "Every upload carries a checksum that S3 verifies: SHA-256 by default, or a full read-back of each object. "
         "The final report gives the number of files copied, failed and remaining."),
        ("Which files were not copied, and why?",
         "Each failed file has a sheet with the cause, often a missing read permission, and the command to run."),
        ("How do I copy without saturating the network?",
         "Draw the office hours on a weekly schedule, with a rate limit or a pause. It can be changed while the copy runs."),
        ("Does it cope with millions of files?",
         "Search and live tracking were measured on a tracking database of 50 million simulated files: a file name is found in about a second. "
         "The copy itself runs on a single server."),
        ("Can I move buckets from MinIO or another S3 storage?",
         "Yes, any S3-compatible bucket can be the source. Object versions and bucket policies are not copied. Try one bucket first."),
        ("Why not simply use rclone?",
         "rclone is excellent on the command line and supports far more storage types. any2s3 adds tracking of each file, explained failures, "
         "a schedule and a report for one job: moving data to S3. {compare}"),
    ],
    "fr": [
        ("Où en est la migration, et quand sera-t-elle finie ?",
         "La page de la tâche montre le pourcentage, le débit, les fichiers en cours et la date de fin estimée, planning compris. "
         "Elle indique aussi ce qui freine la copie : source, réseau, S3 ou limite de débit."),
        ("Que se passe-t-il si le réseau, le NAS ou le serveur tombe ?",
         "La copie reprend à la première partie manquante, toute seule si vous le choisissez. Les parties déjà confirmées par le S3 ne sont pas renvoyées."),
        ("Comment vérifier que tous les fichiers sont bien arrivés ?",
         "Chaque envoi porte une empreinte contrôlée par le S3 : SHA-256 par défaut, ou relecture complète de chaque objet. "
         "Le rapport final donne le nombre de fichiers copiés, en échec et restants."),
        ("Quels fichiers n'ont pas été copiés, et pourquoi ?",
         "Chaque fichier en échec a une fiche avec la cause, souvent un droit de lecture manquant, et la commande à lancer."),
        ("Comment copier sans saturer le réseau ?",
         "Dessinez les heures de bureau sur un planning hebdomadaire, avec une limite de débit ou une pause. Il se modifie pendant la copie."),
        ("Est-ce que cela tient avec des millions de fichiers ?",
         "La recherche et le suivi en direct ont été mesurés sur un suivi de 50 millions de fichiers simulés : un nom de fichier est retrouvé en une seconde environ. "
         "La copie elle-même tourne sur un seul serveur."),
        ("Peut-on migrer des buckets depuis MinIO ou un autre S3 ?",
         "Oui, tout bucket compatible S3 peut servir de source. Les versions d'objets et les politiques du bucket ne sont pas copiées. Commencez par un seul bucket."),
        ("Pourquoi ne pas simplement utiliser rclone ?",
         "rclone est excellent en ligne de commande et gère bien plus de stockages. any2s3 ajoute le suivi de chaque fichier, des échecs expliqués, "
         "un planning et un rapport, pour un seul usage : migrer vers S3. {compare}"),
    ],
}


# ------------------------------------------------------------------ captures
def import_shots(folder: Path) -> None:
    from PIL import Image

    IMG.mkdir(parents=True, exist_ok=True)
    wanted = {}
    for c in CASES:
        fr, en, crop = c["shot"]
        for lang, name in (("fr", fr), ("en", en)):
            if name:
                wanted[f"{c['id']}-{lang}.png"] = (name, crop)
    missing = [n for n, _ in wanted.values() if not (folder / f"{n}.png").exists()]
    if missing:
        sys.exit(f"captures absentes de {folder} : {', '.join(missing)}")
    for old in IMG.glob("*.png"):
        if old.name not in wanted:
            old.unlink()
    for out, (name, crop) in wanted.items():
        im = Image.open(folder / f"{name}.png").convert("RGB")
        if crop:
            im = im.crop((crop[0], crop[1], min(crop[2], im.width), min(crop[3], im.height)))
        im.quantize(128, dither=Image.Dither.NONE).save(IMG / out, optimize=True)


def shot_for(case: dict, lang: str) -> tuple[str, bool]:
    """(nom du fichier, langue conforme à la page)"""
    if lang == "en" and case["shot"][1]:
        return f"{case['id']}-en.png", True
    return f"{case['id']}-fr.png", lang == "fr"


def png_size(name: str) -> tuple[int, int]:
    b = (IMG / name).read_bytes()[16:24]
    return int.from_bytes(b[:4], "big"), int.from_bytes(b[4:], "big")


# ------------------------------------------------------------------ cas de test, en Markdown
def tests_intro(lang: str) -> tuple[str, str]:
    if lang == "fr":
        return ("Cas de test de any2s3",
                f"Chacun des {len(CASES)} cas ci-dessous est un test automatique, rejoué avant chaque version dans un vrai navigateur, "
                "avec un vrai serveur any2s3 et deux serveurs S3 de test différents. Les captures sont prises pendant ces tests, "
                "sur de petites données d'essai : les débits affichés ne sont pas des mesures de performance.")
    return ("any2s3 test cases",
            f"Each of the {len(CASES)} cases below is an automated test, run before every release in a real browser, with a real any2s3 "
            "server and two different test S3 servers. The screenshots are taken during these tests, on small sample data: the "
            "rates shown are not performance figures.")


SYS_TITLE = {"fr": "Tests sans écran", "en": "Tests without a screen"}
SYS_INTRO = {
    "fr": "Une sélection des tests du moteur et de l'API. L'installation du RPM, la mise à jour depuis nfs2s3 0.6 et la "
          f"désinstallation sont testées dans Rocky Linux 9 par [test-upgrade.sh]({REPO}/blob/main/packaging/rpm/test-upgrade.sh).",
    "en": "A selection of the engine and API tests. RPM installation, the upgrade from nfs2s3 0.6 and removal are tested in "
          f"Rocky Linux 9 by [test-upgrade.sh]({REPO}/blob/main/packaging/rpm/test-upgrade.sh).",
}
RUN_TITLE = {"fr": "Rejouer les tests", "en": "Run the tests yourself"}
RUN_CMD = 'pip install -e ".[web,test]"\n(cd web && npm ci && npm run build)\npython3 -m pytest\nANY2S3_UI_SHOTS=/tmp/captures python3 -m pytest tests/e2e'


def tests_md(lang: str) -> str:
    t, (title, intro) = T[lang], tests_intro(lang)
    links = "🇬🇧 [English](TEST-CASES.md) | 🇫🇷 Français" if lang == "fr" else "🇬🇧 English | 🇫🇷 [Français](CAS-DE-TEST.md)"
    out = [f"# {title}", "", links, "", intro, "", f"## {t['contents']}", ""]
    out += [f"{i}. [{c[lang][0]}](#{c['id']})" for i, c in enumerate(CASES, 1)]
    for i, c in enumerate(CASES, 1):
        name, goal, steps, expected = c[lang]
        img, native = shot_for(c, lang)
        out += ["", f'<a id="{c["id"]}"></a>', "", f"## {i}. {name}", "", f"**{t['goal']}{' :' if lang == 'fr' else ':'}** {goal}", "",
                f"**{t['steps']}**", "", *[f"{n}. {s}" for n, s in enumerate(steps, 1)], "",
                f"**{t['expected']}**", "", *[f"- {e}" for e in expected], "",
                f"{t['test']}{' :' if lang == 'fr' else ':'} [`{c['test']}`](../{E2E})", "", f"![{name}](images/tests/{img})"]
        if not native:
            out += ["", f"*{t['screen_fr']}*"]
    out += ["", f"## {SYS_TITLE[lang]}", "", SYS_INTRO[lang], "",
            "| Situation | Test |", "|---|---|"]
    out += [f"| {fr if lang == 'fr' else en} | [`{test}`](../{path}) |" for test, path, fr, en in SYSTEM]
    out += ["", f"## {RUN_TITLE[lang]}", "", "```bash", RUN_CMD, "```"]
    return "\n".join(out) + "\n"


# ------------------------------------------------------------------ site
def render_md(path: Path, lang: str) -> str:
    """Page Markdown du dépôt -> HTML, liens internes redirigés vers le site ou vers GitHub."""
    import markdown

    text = path.read_text("utf-8")
    text = "\n".join(line for line in text.splitlines() if not line.startswith("🇬🇧"))
    body = markdown.markdown(text, extensions=["tables", "fenced_code", "toc", "sane_lists"])
    up = "" if lang == "en" else "../"
    site = {"COMPARISON.md": "nfs-to-s3-tools.html", "COMPARAISON.md": "outils-nfs-vers-s3.html"}

    def link(m):
        href = m.group(1)
        if href in site:
            return f'href="{site[href]}"'
        if href.endswith(".md"):
            return f'href="{REPO}/blob/main/docs/{href}"'
        return m.group(0)

    body = re.sub(r'href="([^"]+)"', link, body).replace('src="images/', f'src="{up}images/')
    return body.replace("<table>", '<div class="table" tabindex="0"><table>').replace("</table>", "</table></div>")


def inline(s: str) -> str:
    s = re.sub(r"`([^`]+)`", r"<code>\1</code>", esc(s, quote=False))
    return re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r'<a href="\2">\1</a>', s)


def figure(img: str, alt: str, up: str, *, lazy: bool = True) -> str:
    w, h = png_size(img)
    load = ' loading="lazy"' if lazy else ' fetchpriority="high"'
    return f'<img src="{up}images/tests/{img}" alt="{esc(alt)}" width="{w}" height="{h}"{load}>'


def tests_html(lang: str) -> str:
    t, up, (title, intro) = T[lang], "" if lang == "en" else "../", tests_intro(lang)
    out = [f"<h1>{esc(title)}</h1>", f'<p class="lead">{esc(intro)}</p>', f"<h2>{t['contents']}</h2>", '<ol class="toc">']
    out += [f'<li><a href="#{c["id"]}">{esc(c[lang][0])}</a></li>' for c in CASES]
    out.append("</ol>")
    for i, c in enumerate(CASES, 1):
        name, goal, steps, expected = c[lang]
        img, native = shot_for(c, lang)
        out += [f'<section class="case" id="{c["id"]}"><h2>{i}. {esc(name)}</h2><p>{esc(goal)}</p><div class="cols"><div>',
                f"<h3>{t['steps']}</h3><ol>" + "".join(f"<li>{esc(s)}</li>" for s in steps) + "</ol></div><div>",
                f"<h3>{t['expected']}</h3><ul>" + "".join(f"<li>{esc(e)}</li>" for e in expected) + "</ul></div></div>",
                f'<p class="ref">{t["test"]}{" :" if lang == "fr" else ":"} <a href="{REPO}/blob/main/{E2E}"><code>{c["test"]}</code></a></p>',
                f'<figure><a href="{up}images/tests/{img}">{figure(img, name, up)}</a>'
                + ("" if native else f"<figcaption>{esc(t['screen_fr'])}</figcaption>") + "</figure></section>"]
    out += [f"<h2>{SYS_TITLE[lang]}</h2><p>{inline(SYS_INTRO[lang])}</p>",
            '<div class="table" tabindex="0"><table><thead><tr><th>Situation</th><th>Test</th></tr></thead><tbody>']
    out += [f'<tr><td>{inline(fr if lang == "fr" else en)}</td><td><a href="{REPO}/blob/main/{path}"><code>{test}</code></a></td></tr>'
            for test, path, fr, en in SYSTEM]
    out += [f"</tbody></table></div><h2>{RUN_TITLE[lang]}</h2><pre><code>{esc(RUN_CMD)}</code></pre>"]
    return "\n".join(out)


def home_html(lang: str) -> str:
    fr, up = lang == "fr", "../" if lang == "fr" else ""
    dash, rep = ("tableau-fr.png", "rapport-fr.png") if fr else ("tableau-en.png", "rapport-en.png")
    h1 = "Migrer un NAS ou un partage NFS vers S3, en sachant toujours où vous en êtes" if fr else \
        "Migrate a NAS or NFS share to S3, and always know where you stand"
    lead = ("any2s3 est un logiciel libre qui copie un partage de fichiers ou un bucket vers Scality, MinIO, Ceph, AWS ou tout autre "
            "stockage compatible S3, et qui se pilote depuis un navigateur." if fr else
            "any2s3 is open source software that copies a file share or a bucket to Scality, MinIO, Ceph, AWS or any other "
            "S3-compatible storage, driven from a browser.")
    get, guide = ("Télécharger le RPM", "Lire le guide de migration") if fr else ("Download the RPM", "Read the migration guide")
    g, te, co = (PAGES[k][1 if fr else 0].removeprefix("fr/") for k in ("guide", "tests", "compare"))
    see = f'<a href="{co}">{"Voir le comparatif" if fr else "See the comparison"}</a>.'
    ask = "".join(f"<div><h3>{esc(a)}</h3><p>{esc(b).replace('{compare}', see)}</p></div>" for a, b in ASK[lang])
    alt1 = "Tableau de bord any2s3 : tâches, activité, derniers lancements et serveur" if fr else \
        "any2s3 dashboard: tasks, activity, latest runs and server"
    alt2 = "Rapport de migration any2s3 : verdict, intégrité, courbe de débit" if fr else \
        "any2s3 migration report: verdict, integrity, rate curve"
    x = (dict(why="Les questions qu'on vous posera pendant la migration", src="Sources et destinations", inst="Installer sur RHEL 9 ou Rocky Linux 9",
              need="Un seul RPM, sans agent ni clé de licence. Seul python3.11 est pris dans AppStream ou dans votre miroir interne ; ensuite, aucun accès internet n'est nécessaire.",
              rep="Une preuve de fin de migration",
              rept="Chaque tâche produit un rapport à imprimer ou à enregistrer en PDF : verdict, périmètre, contrôle d'intégrité, "
                   "échecs, courbe de débit et lancements.",
              th=("Source", "Destination"), rows=[("Partage NFS monté sur le serveur", "Scality RING et ARTESCA"),
                                                  ("Partage SMB/CIFS monté sur le serveur", "MinIO, Ceph"),
                                                  ("Disque local", "AWS S3"), ("Bucket S3", "Autre stockage compatible S3")],
              lim="Limites à connaître",
              limt="Un seul serveur fait la copie, les ACL NFSv4 et SMB ne sont pas conservées, et les tests automatiques utilisent des "
                   f'serveurs S3 de test : faites un essai sur votre stockage avant une vraie migration. <a href="{co}">Comparer avec les autres outils</a>.',
              tests=f'{len(CASES)} situations, des coupures aux fichiers illisibles, sont testées automatiquement et illustrées. '
                    f'<a href="{te}">Voir les cas de test</a>.', testh="Testé avant chaque version") if fr else
         dict(why="The questions you will be asked during the migration", src="Sources and destinations", inst="Install on RHEL 9 or Rocky Linux 9",
              need="One RPM, no agent and no license key. Only python3.11 comes from AppStream or your internal mirror; after that, no internet access is needed.",
              rep="Evidence that the migration is complete",
              rept="Each task produces a report to print or save as PDF: verdict, scope, integrity check, failures, rate curve and runs.",
              th=("Source", "Destination"), rows=[("NFS share mounted on the server", "Scality RING and ARTESCA"),
                                                  ("SMB/CIFS share mounted on the server", "MinIO, Ceph"),
                                                  ("Local disk", "AWS S3"), ("S3 bucket", "Other S3-compatible storage")],
              lim="Limits to know about",
              limt="A single server does the copy, NFSv4 and SMB ACLs are not kept, and the automated tests use test S3 servers: try it "
                   f'on your own storage before a real migration. <a href="{co}">Compare with other tools</a>.',
              tests=f'{len(CASES)} situations, from outages to unreadable files, are tested automatically and illustrated. '
                    f'<a href="{te}">See the test cases</a>.', testh="Tested before every release"))
    rows = "".join(f"<tr><td>{esc(a)}</td><td>{esc(b)}</td></tr>" for a, b in x["rows"])
    cmd = "sudo dnf install ./any2s3-*.el9.x86_64.rpm\nsudo any2s3 user add admin --role admin\nsudo systemctl enable --now any2s3"
    return f"""<div class="hero"><h1>{esc(h1)}</h1><p class="lead">{esc(lead)}</p>
<p class="cta"><a class="btn" href="{REPO}/releases/latest">{get}</a> <a href="{g}">{guide}</a></p></div>
<figure class="wide">{figure(dash, alt1, up, lazy=False)}</figure>
<h2>{x['why']}</h2><div class="facts">{ask}</div>
<h2>{x['src']}</h2><div class="table" tabindex="0"><table><thead><tr><th>{x['th'][0]}</th><th>{x['th'][1]}</th></tr></thead><tbody>{rows}</tbody></table></div>
<h2>{x['inst']}</h2><pre><code>{esc(cmd)}</code></pre><p>{x['need']}</p>
<h2>{x['rep']}</h2><p>{x['rept']}</p><figure>{figure(rep, alt2, up)}</figure>
<h2>{x['testh']}</h2><p>{x['tests']}</p>
<h2>{x['lim']}</h2><p>{x['limt']}</p>"""



def page(key: str, lang: str, body: str) -> str:
    t, (title, desc) = T[lang], META[lang][key]
    k = 0 if lang == "en" else 1
    up = "" if lang == "en" else "../"
    url = {code: SITE + PAGES[key][i] for i, code in enumerate(("en", "fr"))}
    home = "./"
    nav = "".join(f'<a href="{PAGES[p][k].removeprefix("fr/")}"{" aria-current=page" if p == key else ""}>{n}</a>' for p, n in t["nav"].items())
    other = (("fr/" + PAGES[key][1].removeprefix("fr/")) if lang == "en" else "../" + PAGES[key][0])
    data: dict = {"@context": "https://schema.org", "inLanguage": lang, "url": url[lang], "description": desc}
    if key == "home":
        data |= {"@type": "SoftwareApplication", "name": "any2s3", "applicationCategory": "UtilitiesApplication",
                 "operatingSystem": "Red Hat Enterprise Linux 9, Rocky Linux 9", "license": "https://opensource.org/license/mit",
                 "downloadUrl": f"{REPO}/releases/latest", "sameAs": REPO, "image": SITE + "images/social.png",
                 "offers": {"@type": "Offer", "price": "0", "priceCurrency": "EUR"}}
    else:
        data |= {"@type": "TechArticle", "headline": title, "image": SITE + "images/social.png",
                 "author": {"@type": "Person", "name": "Wajdiaoun", "url": "https://github.com/Wajdiaoun"}}
    verify = f'<meta name="google-site-verification" content="{GOOGLE}">\n' if key == "home" else ""
    return f"""<!doctype html>
<html lang="{lang}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(title)}</title>
<meta name="description" content="{esc(desc)}">
<link rel="canonical" href="{url[lang]}">
{verify}<link rel="alternate" hreflang="en" href="{url['en']}">
<link rel="alternate" hreflang="fr" href="{url['fr']}">
<link rel="alternate" hreflang="x-default" href="{url['en']}">
<meta property="og:type" content="{'website' if key == 'home' else 'article'}">
<meta property="og:site_name" content="any2s3">
<meta property="og:title" content="{esc(title)}">
<meta property="og:description" content="{esc(desc)}">
<meta property="og:url" content="{url[lang]}">
<meta property="og:locale" content="{'en_US' if lang == 'en' else 'fr_FR'}">
<meta property="og:image" content="{SITE}images/social.png">
<meta property="og:image:width" content="1280"><meta property="og:image:height" content="640">
<meta name="twitter:card" content="summary_large_image">
<link rel="icon" href="{up}images/logo.svg" type="image/svg+xml">
<link rel="stylesheet" href="{up}site.css">
<script type="application/ld+json">{json.dumps(data, ensure_ascii=False)}</script>
</head>
<body>
<a class="skip" href="#content">{t['skip']}</a>
<header><div class="bar"><a class="brand" href="{home}"><img src="{up}images/logo.svg" alt="" width="30" height="30">any2s3</a>
<nav>{nav}<a href="{REPO}">GitHub</a><a href="{other or './'}" hreflang="{'fr' if lang == 'en' else 'en'}" lang="{'fr' if lang == 'en' else 'en'}">{t['other']}</a></nav></div></header>
<main id="content" class="{key}">
{body}
</main>
<footer>{t['foot']} <a href="{REPO}">GitHub</a>.</footer>
</body>
</html>
"""


def outputs() -> dict[str, str]:
    """Tous les fichiers produits : chemin sous docs/ -> contenu."""
    out = {"CAS-DE-TEST.md": tests_md("fr"), "TEST-CASES.md": tests_md("en"), ".nojekyll": ""}
    md = {"guide": ("MIGRATE-NFS-TO-S3.md", "MIGRER-NFS-VERS-S3.md"), "compare": ("COMPARISON.md", "COMPARAISON.md")}
    for k, lang in enumerate(("en", "fr")):
        for key, paths in PAGES.items():
            body = home_html(lang) if key == "home" else tests_html(lang) if key == "tests" else render_md(DOCS / md[key][k], lang)
            name = paths[k] + ("index.html" if key == "home" else "")
            out[name] = page(key, lang, body)
    urls = "".join(
        f'<url><loc>{SITE}{p[k]}</loc>'
        + "".join(f'<xhtml:link rel="alternate" hreflang="{code}" href="{SITE}{p[j]}"/>' for j, code in enumerate(("en", "fr")))
        + "</url>\n" for p in PAGES.values() for k in (0, 1))
    out["sitemap.xml"] = ('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" '
                          f'xmlns:xhtml="http://www.w3.org/1999/xhtml">\n{urls}</urlset>\n')
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--shots", type=Path, help="dossier des captures prises par les tests (ANY2S3_UI_SHOTS)")
    a = ap.parse_args()
    if a.shots:
        import_shots(a.shots)
    (DOCS / "fr").mkdir(exist_ok=True)
    for name, content in outputs().items():
        (DOCS / name).write_text(content, "utf-8")
        print("docs/" + name)
