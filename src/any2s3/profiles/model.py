"""Profil de copie : description complète, portable et sans secret d'une migration.

Les annotations utilisent typing.Optional/List pour rester compatibles Python 3.9
(Python par défaut de RHEL 9).
"""

from __future__ import annotations

from any2s3.i18n import tr

import re
from pathlib import Path
from typing import List, Literal, Optional

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from ..units import parse_duration, parse_rate, parse_size

PROFILE_VERSION = 1
DAY_NAMES = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
_DAY_ALIASES = {
    "lun": "mon", "mar": "tue", "mer": "wed", "jeu": "thu", "ven": "fri", "sam": "sat", "dim": "sun",
}
_TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$|^24:00$")
_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def expand_days(spec: List[str]) -> List[int]:
    """['mon-fri', 'sun'] -> [0, 1, 2, 3, 4, 6]."""
    out: List[int] = []
    for item in spec:
        for token in str(item).lower().replace(" ", "").split(","):
            if not token:
                continue
            if token in ("all", "tous", "*"):
                out.extend(range(7))
                continue
            if "-" in token:
                a, b = token.split("-", 1)
                ia, ib = _day_index(a), _day_index(b)
                i = ia
                while True:
                    out.append(i)
                    if i == ib:
                        break
                    i = (i + 1) % 7
            else:
                out.append(_day_index(token))
    return sorted(set(out))


def _day_index(token: str) -> int:
    token = _DAY_ALIASES.get(token[:3], token[:3])
    if token not in DAY_NAMES:
        raise ValueError(tr('jour inconnu : {token!r} (mon..sun ou lun..dim)', token=token))
    return DAY_NAMES.index(token)


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class S3Location(_Strict):
    """Un emplacement S3 : adresse, bucket, préfixe et identifiants (destination, ou source S3)."""
    endpoint: Optional[str] = None
    region: str = "us-east-1"
    bucket: str
    prefix: str = ""
    credentials: Optional[str] = None  # "ref:<nom>", "env" ou absent (chaîne boto3 par défaut)
    addressing_style: Literal["path", "virtual", "auto"] = "path"
    verify_tls: bool = True
    ca_bundle: Optional[str] = None

    @field_validator("bucket")
    @classmethod
    def _check_bucket(cls, v):
        if not re.fullmatch(r"[a-z0-9][a-z0-9.\-_]{1,254}", v):
            raise ValueError(tr('nom de bucket invalide : {v!r}', v=v))
        return v

    @field_validator("prefix")
    @classmethod
    def _check_prefix(cls, v):
        v = v.lstrip("/")
        if v and not v.endswith("/"):
            v += "/"
        return v

    @field_validator("credentials")
    @classmethod
    def _check_creds(cls, v):
        if v is not None and v != "env" and not v.startswith("ref:"):
            raise ValueError(tr("credentials doit valoir 'env', 'ref:<nom>' ou être absent"))
        return v

    @property
    def url(self) -> str:
        """s3://bucket/préfixe (adresse) : pour l'affichage et pour reconnaître un changement de cible."""
        where = self.endpoint or f"AWS {self.region}"
        return f"s3://{self.bucket}/{self.prefix} ({where})"


SOURCE_TYPES = ("files", "s3")


class Source(_Strict):
    """Source d'une copie.

    type « files » (défaut) : un répertoire de ce serveur (disque local, ou partage NFS / SMB monté).
    type « s3 » : un bucket S3 (Scality, MinIO, Ceph, AWS…), décrit dans `s3`.
    """
    type: Literal["files", "s3"] = "files"
    path: Optional[str] = None
    s3: Optional[S3Location] = None
    follow_symlinks: bool = False
    min_age: Optional[str] = None
    exclude: List[str] = Field(default_factory=list)

    @field_validator("min_age")
    @classmethod
    def _check_age(cls, v):
        if v is not None:
            parse_duration(v)
        return v

    @model_validator(mode="after")
    def _check_type(self):
        if self.type == "files":
            if not self.path:
                raise ValueError(tr('source.path : répertoire source obligatoire (source de type « files »)'))
            self.s3 = None
        else:
            if self.s3 is None:
                raise ValueError(tr('source.s3 : bucket source obligatoire (source de type « s3 »)'))
            self.path = None
            self.follow_symlinks = False
        return self

    @property
    def min_age_seconds(self) -> float:
        return parse_duration(self.min_age) if self.min_age else 0.0

    @property
    def label(self) -> str:
        """Ce qui est copié, en une ligne : le répertoire, ou s3://bucket/préfixe (adresse)."""
        return self.path if self.type == "files" else self.s3.url  # type: ignore[union-attr]


class Destination(S3Location):
    storage_class: Optional[str] = None


class Network(_Strict):
    proxy: Optional[str] = None
    proxy_credentials: Optional[str] = None
    no_proxy: List[str] = Field(default_factory=list)
    connect_timeout: float = 30
    read_timeout: float = 120

    @field_validator("proxy_credentials")
    @classmethod
    def _check_creds(cls, v):
        if v is not None and not v.startswith("ref:"):
            raise ValueError(tr("proxy_credentials doit valoir 'ref:<nom>'"))
        return v


class Copy(_Strict):
    workers: int = Field(8, ge=1, le=256)
    part_concurrency: int = Field(4, ge=1, le=64)
    part_size: str = "64MiB"
    multipart_threshold: str = "64MiB"
    max_part_size: str = "5GiB"
    max_parts: int = Field(10000, ge=1, le=10000)
    max_object_size: str = "5TiB"
    memory_budget: str = "1GiB"
    verify: Literal["none", "size", "sha256", "download"] = "sha256"
    overwrite: Literal["never", "if-different", "always"] = "if-different"
    rate: Optional[str] = None
    preserve_metadata: bool = True
    check_etag: bool = True
    retries: int = Field(5, ge=0, le=50)

    @field_validator("part_size", "multipart_threshold", "max_part_size", "max_object_size", "memory_budget")
    @classmethod
    def _check_size(cls, v):
        parse_size(v)
        return v

    @field_validator("rate")
    @classmethod
    def _check_rate(cls, v):
        if v is not None:
            parse_rate(v)
        return v

    @model_validator(mode="after")
    def _coherence(self):
        five_mib = 5 * 1024 * 1024
        if parse_size(self.part_size) < five_mib:
            raise ValueError(tr('part_size doit faire au moins 5MiB (minimum S3)'))
        if parse_size(self.max_part_size) < parse_size(self.part_size):
            raise ValueError(tr('max_part_size doit être >= part_size'))
        if parse_size(self.memory_budget) < parse_size(self.part_size):
            raise ValueError(tr('memory_budget doit être >= part_size'))
        if parse_size(self.multipart_threshold) > parse_size(self.memory_budget):
            raise ValueError(tr('multipart_threshold doit être <= memory_budget'))
        if parse_size(self.multipart_threshold) < 1:
            raise ValueError(tr('multipart_threshold doit être > 0'))
        return self


class Window(_Strict):
    days: List[str]
    from_: str = Field(alias="from")
    to: str
    rate: str

    @field_validator("days")
    @classmethod
    def _check_days(cls, v):
        if not expand_days(v):
            raise ValueError(tr('au moins un jour est requis'))
        return v

    @field_validator("from_", "to")
    @classmethod
    def _check_time(cls, v):
        if not _TIME_RE.match(v):
            raise ValueError(tr('heure invalide : {v!r} (format HH:MM)', v=v))
        return v

    @field_validator("rate")
    @classmethod
    def _check_rate(cls, v):
        parse_rate(v)
        return v


class Schedule(_Strict):
    timezone: str = "Europe/Paris"
    windows: List[Window] = Field(default_factory=list)

    @field_validator("timezone")
    @classmethod
    def _check_tz(cls, v):
        from zoneinfo import ZoneInfo

        try:
            ZoneInfo(v)
        except Exception as exc:  # noqa: BLE001
            raise ValueError(tr('fuseau horaire inconnu : {v!r}', v=v)) from exc
        return v


class Logs(_Strict):
    """Journal d'activité de chaque lancement (consultable dans l'interface et dans <état>/jobs/<nom>/logs).

    errors : avertissements et erreurs ; normal : étapes, planning, erreurs ;
    files : en plus, une ligne par fichier (copié, identique, en échec, avec durée et débit) ;
    debug : en plus, le détail interne (parts, reprises, appels S3 retentés).
    """
    level: Literal["errors", "normal", "files", "debug"] = "normal"
    keep_runs: int = Field(30, ge=1, le=1000)
    # taille d'un fichier de journal ; au-delà il est compressé (gzip) et un nouveau commence ;
    # max_files fichiers gardés par lancement (le plus ancien est effacé ensuite)
    max_size: str = "50MiB"
    max_files: int = Field(10, ge=1, le=1000)
    compress: bool = True
    # langue des journaux et des messages de la tâche : fr ou en ; vide = français pour le service,
    # langue de la session pour la commande en ligne
    lang: Optional[Literal["fr", "en"]] = None

    @field_validator("max_size")
    @classmethod
    def _check_size(cls, v):
        if parse_size(v) < 64 * 1024:
            raise ValueError(tr('max_size : au moins 64KiB'))
        return v


class Tracking(_Strict):
    """Suivi des fichiers. search_index : index de recherche des chemins, pour retrouver un fichier en moins
    d'une seconde parmi des millions (environ 60 à 150 Mio par million de fichiers, construit après le scan)."""
    search_index: bool = True


class Resilience(_Strict):
    """Coupures et redémarrages.

    source_unavailable / s3_unavailable : « wait » attend le retour (vérification toutes les
    check_every, au plus max_wait ; 0 = sans limite) puis reprend seul ; « stop » arrête la tâche,
    reprenable à la main. Rien n'est compté en échec pendant une coupure.
    after_restart : après un arrêt du service, un redémarrage ou un plantage du serveur, « auto »
    relance la tâche au démarrage, « manual » attend un clic sur « Reprendre ».
    quick_resume : une reprise après interruption repart de la liste du dernier scan complet, sans
    re-parcourir la source (les fichiers apparus depuis sont pris au lancement complet suivant).
    retry_passes : nouvelles tentatives des fichiers en échec, en fin de copie.
    """
    source_unavailable: Literal["wait", "stop"] = "wait"
    s3_unavailable: Literal["wait", "stop"] = "wait"
    check_every: str = "30s"
    max_wait: str = "24h"
    after_restart: Literal["auto", "manual"] = "auto"
    quick_resume: bool = True
    retry_passes: int = Field(1, ge=0, le=10)

    @field_validator("check_every", "max_wait")
    @classmethod
    def _check_duration(cls, v):
        parse_duration(v)
        return v

    @field_validator("check_every")
    @classmethod
    def _check_interval(cls, v):
        if not 1 <= parse_duration(v) <= 3600:
            raise ValueError(tr('entre 1s et 1h'))
        return v

    @property
    def check_seconds(self) -> float:
        return parse_duration(self.check_every)

    @property
    def max_wait_seconds(self) -> float:
        return parse_duration(self.max_wait)


class Profile(_Strict):
    version: int = PROFILE_VERSION
    name: str
    source: Source
    destination: Destination
    network: Network = Field(default_factory=Network)
    copy_: Copy = Field(default_factory=Copy, alias="copy")
    schedule: Schedule = Field(default_factory=Schedule)
    logs: Logs = Field(default_factory=Logs)
    resilience: Resilience = Field(default_factory=Resilience)
    tracking: Tracking = Field(default_factory=Tracking)

    @field_validator("version")
    @classmethod
    def _check_version(cls, v):
        if v > PROFILE_VERSION:
            raise ValueError(tr('profil en version {v}, cet outil ne connaît que la version {PROFILE_VERSION}', v=v, PROFILE_VERSION=PROFILE_VERSION))
        return v

    @field_validator("name")
    @classmethod
    def _check_name(cls, v):
        if not _NAME_RE.fullmatch(v):
            raise ValueError(tr('name : lettres, chiffres, . _ - (64 caractères max)'))
        return v

    # --- import / export -------------------------------------------------
    @classmethod
    def load(cls, path: str | Path) -> "Profile":
        with open(path, encoding="utf-8") as fh:
            data = yaml.safe_load(fh)
        if not isinstance(data, dict):
            raise ValueError(tr('{path} : le profil doit être un objet YAML', path=path))
        return cls.model_validate(data)

    def to_yaml(self) -> str:
        data = self.model_dump(by_alias=True, exclude_none=True)
        if data["source"].get("type") == "files":
            # valeur par défaut : non écrite, pour que le profil reste lisible par les versions 0.7 et avant
            del data["source"]["type"]
        elif data["source"].get("type") == "s3":
            data["source"].pop("follow_symlinks", None)
        return yaml.safe_dump(data, sort_keys=False, allow_unicode=True, default_flow_style=False)

    def save(self, path: str | Path) -> None:
        Path(path).write_text(self.to_yaml(), encoding="utf-8")
