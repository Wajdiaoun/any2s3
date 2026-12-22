"""Langue des messages : français (référence, texte du code) ou anglais (catalogue en.py).

Les textes sont écrits en français dans le code et passés à tr() ; le catalogue anglais les
associe à leur traduction. La langue d'un message est, dans l'ordre :
1. celle de la requête web en cours (choix de l'utilisateur, en-tête Accept-Language) ;
2. pour les fils d'une tâche (scan, envois…), celle de son profil (logs.lang) ;
3. ANY2S3_LANG, sinon la langue du système pour la commande en ligne ;
4. le français.
"""

from __future__ import annotations

import contextvars
import os
import threading

LANGS = ("fr", "en")
_request: contextvars.ContextVar[str | None] = contextvars.ContextVar("any2s3_lang", default=None)
_threads: dict[str, str] = {}          # préfixe des fils d'une tâche (« <profil>: ») -> langue
_lock = threading.Lock()
_catalog: dict[str, dict[str, str]] = {}


def normalize(lang: str | None) -> str | None:
    """'en-US,en;q=0.9' -> 'en' ; une langue inconnue -> None."""
    if not lang:
        return None
    for part in str(lang).replace("_", "-").split(","):
        code = part.split(";")[0].strip().lower().split("-")[0]
        if code in LANGS:
            return code
    return None


_default: str | None = None   # fixée par la commande en ligne (langue du système)


def set_default(lang: str | None) -> None:
    global _default
    _default = normalize(lang)


def default_lang() -> str:
    return _default or normalize(os.environ.get("ANY2S3_LANG")) or "fr"


def system_lang() -> str:
    """Commande en ligne : ANY2S3_LANG, sinon la langue de la session (LC_ALL, LC_MESSAGES, LANG)."""
    for var in ("ANY2S3_LANG", "LC_ALL", "LC_MESSAGES", "LANG"):
        lang = normalize(os.environ.get(var))
        if lang:
            return lang
    return "fr"


def set_request_lang(lang: str | None):
    return _request.set(normalize(lang))


def reset_request_lang(token) -> None:
    _request.reset(token)


def bind_thread_prefix(prefix: str, lang: str) -> None:
    with _lock:
        _threads[prefix] = normalize(lang) or "fr"


def unbind_thread_prefix(prefix: str) -> None:
    with _lock:
        _threads.pop(prefix, None)


def current() -> str:
    lang = _request.get()
    if lang:
        return lang
    name = threading.current_thread().name
    if _threads:
        with _lock:
            for prefix, lang in _threads.items():
                if name.startswith(prefix):
                    return lang
    return default_lang()


def _load(lang: str) -> dict[str, str]:
    if lang not in _catalog:
        if lang == "en":
            from .en import EN
            _catalog[lang] = EN
        else:
            _catalog[lang] = {}
    return _catalog[lang]


def translate(text: str, lang: str | None = None) -> str:
    lang = lang or current()
    if lang == "fr":
        return text
    return _load(lang).get(text, text)


def tr(text: str, /, **kw) -> str:
    """Texte traduit dans la langue courante, puis complété : tr("{n} fichier(s)", n=3)."""
    t = translate(text)
    return t.format(**kw) if kw else t


def N_(text: str) -> str:
    """Marque un texte à traduire plus tard (tables de libellés) : renvoyé tel quel."""
    return text


def carry(fn):
    """Enveloppe fn pour qu'un autre fil l'exécute dans la langue du fil appelant."""
    lang = current()

    def run(*a, **kw):
        token = _request.set(lang)
        try:
            return fn(*a, **kw)
        finally:
            _request.reset(token)
    return run


_ = translate   # pour les messages des journaux (formatés par logging : « %s », « %d »)
