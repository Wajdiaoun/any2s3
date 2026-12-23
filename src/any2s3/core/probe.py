"""Test de connexion pas à pas : source, réseau (DNS, port, TLS, HTTP), identifiants, droits S3.

Chaque étape a un délai court : le test complet dure au plus une trentaine de secondes,
même quand le S3 ne répond pas ou qu'un montage NFS est bloqué. Les étapes sont publiées
au fur et à mesure (`on_change`) pour un affichage en direct, et chaque échec est
accompagné d'un conseil concret.
"""

from __future__ import annotations

from any2s3.i18n import N_, carry, tr

import base64
import hashlib
import http.client
import ipaddress
import os
import socket
import ssl
import threading
import time
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Callable, Optional
from urllib.parse import urlsplit

from ..units import human_size
from .transfer import _error_code, describe

NET_TIMEOUT = 5.0     # DNS, connexion TCP, poignée de main TLS
HTTP_TIMEOUT = 8.0    # première réponse HTTP du service
SOURCE_TIMEOUT = 5.0  # lecture du répertoire source (montage NFS bloqué)

STEPS = [
    ("source", N_("Source : répertoire lisible")),
    ("endpoint", N_("Adresse du S3")),
    ("proxy", N_("Proxy")),
    ("dns", N_("Résolution DNS")),
    ("tcp", N_("Port TCP joignable")),
    ("tls", N_("Chiffrement TLS et certificat")),
    ("http", N_("Réponse du service S3")),
    ("credentials", N_("Identifiants S3")),
    ("bucket", N_("Accès au bucket (lecture)")),
    ("write", N_("Écriture, intégrité et métadonnées")),
    ("multipart", N_("Envoi en plusieurs parties (gros fichiers)")),
]

LOOPBACK_HINT = N_("127.0.0.1 et localhost désignent ce serveur any2s3 lui-même, pas votre poste ni le stockage : "
                 "indiquez l'adresse du S3 telle qu'on la joint depuis ce serveur.")


@dataclass
class Step:
    id: str
    label: str
    status: str = "pending"      # pending | running | ok | warn | fail | skip
    detail: str = ""
    hint: str = ""
    ms: Optional[int] = None


class StepFailed(Exception):
    def __init__(self, detail: str, hint: str = ""):
        super().__init__(detail)
        self.detail, self.hint = detail, hint


def _with_timeout(fn: Callable, timeout: float):
    """Exécute fn dans un fil à part : un appel bloqué (DNS, NFS) ne bloque pas le test."""
    box: dict = {}

    def target():
        try:
            box["value"] = fn()
        except BaseException as exc:  # noqa: BLE001
            box["error"] = exc

    t = threading.Thread(target=carry(target), daemon=True, name="probe-call")
    t.start()
    t.join(timeout)
    if t.is_alive():
        raise TimeoutError
    if "error" in box:
        raise box["error"]
    return box.get("value")


def _mount_of(path: str) -> tuple[str, str, str] | None:
    """(point de montage, type, source) du système de fichiers qui contient path."""
    try:
        real = os.path.realpath(path)
        best = None
        with open("/proc/self/mounts", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                parts = line.split()
                if len(parts) < 3:
                    continue
                src, mnt, fstype = parts[0], parts[1].replace("\\040", " "), parts[2]
                if real == mnt or real.startswith(mnt.rstrip("/") + "/"):
                    if best is None or len(mnt) > len(best[0]):
                        best = (mnt, fstype, src)
        return best
    except OSError:
        return None


def _mask(key: str) -> str:
    return key[:4] + "…" + key[-2:] if len(key) > 8 else "…"


def _is_loopback(host: str) -> bool:
    if host.lower() in ("localhost", "localhost.localdomain"):
        return True
    try:
        return ipaddress.ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False


class Probe:
    def __init__(self, profile, store, *, client_factory=None, on_change: Callable[[Step], None] | None = None):
        self.profile = profile
        self.store = store
        self.client_factory = client_factory
        self.on_change = on_change
        self.steps = [Step(i, tr(label)) for i, label in STEPS]
        self._by_id = {s.id: s for s in self.steps}
        if profile.source.type == "s3":
            self._by_id["source"].label = "Source : bucket S3 lisible"
        self._lock = threading.Lock()
        self.started = time.time()
        self.finished: float | None = None
        self.current: str | None = None

    # ------------------------------------------------------------------ état
    def snapshot(self) -> dict:
        with self._lock:
            steps = [asdict(s) for s in self.steps]
        fails = sum(1 for s in steps if s["status"] == "fail")
        warns = sum(1 for s in steps if s["status"] == "warn")
        return {"steps": steps, "done": self.finished is not None, "ok": self.finished is not None and not fails,
                "failures": fails, "warnings": warns, "current": self.current,
                "elapsed": round((self.finished or time.time()) - self.started, 1)}

    def _start(self, sid: str) -> float:
        with self._lock:
            self._by_id[sid].status = "running"
            self.current = sid
        self._emit(sid, final=False)
        return time.monotonic()

    def _done(self, sid: str, status: str, detail: str = "", hint: str = "", t0: float | None = None) -> None:
        with self._lock:
            s = self._by_id[sid]
            s.status, s.detail, s.hint = status, detail, hint
            s.ms = int((time.monotonic() - t0) * 1000) if t0 is not None else None
            if self.current == sid:
                self.current = None
        self._emit(sid, final=True)

    def _skip(self, sids, why: str) -> None:
        for sid in sids:
            if self._by_id[sid].status == "pending":
                self._done(sid, "skip", why)

    def _emit(self, sid: str, final: bool) -> None:
        if self.on_change and final:
            self.on_change(self._by_id[sid])

    def _step(self, sid: str, fn) -> bool:
        """Lance une étape : fn renvoie (statut, détail[, conseil]) ou lève StepFailed."""
        t0 = self._start(sid)
        try:
            res = fn()
            status, detail = res[0], res[1]
            hint = res[2] if len(res) > 2 else ""
            self._done(sid, status, detail, hint, t0)
            return status in ("ok", "warn", "skip")
        except StepFailed as exc:
            self._done(sid, "fail", exc.detail, exc.hint, t0)
        except Exception as exc:  # noqa: BLE001
            self._done(sid, "fail", describe(exc), "", t0)
        return False

    # ------------------------------------------------------------------ déroulé
    def run(self) -> dict:
        try:
            self._run()
        finally:
            self.finished = time.time()
        return self.snapshot()

    def _run(self) -> None:
        self._step("source", self._check_source)
        if not self._step("endpoint", self._check_endpoint):
            self._skip([s for s, _ in STEPS], tr("non testé : corriger d'abord l'adresse du S3"))
            return
        network_ok = self._step("proxy", self._check_proxy)
        if network_ok:
            if self._proxy:
                network_ok = self._through_proxy()
            else:
                network_ok = (self._step("dns", self._check_dns) and self._step("tcp", self._check_tcp)
                              and self._step("tls", self._check_tls) and self._step("http", self._check_http))
        if not network_ok:
            self._skip(["dns", "tcp", "tls", "http", "credentials", "bucket", "write", "multipart"],
                       tr('non testé : le réseau ne permet pas encore de joindre le S3'))
            return
        if not self._step("credentials", self._check_credentials):
            self._skip(["bucket", "write", "multipart"], tr("non testé : identifiants à corriger d'abord"))
            return
        self._client = None
        bucket_ok = self._step("bucket", self._check_bucket)
        if not bucket_ok and self._bucket_fatal:
            self._skip(["write", "multipart"], tr("non testé : le bucket n'est pas accessible"))
            return
        self._step("write", self._check_write)
        self._step("multipart", self._check_multipart)

    # ------------------------------------------------------------------ source
    def _check_source(self):
        if self.profile.source.type == "s3":
            return self._check_source_s3()
        from .scanner import ForbiddenSource, check_source_path
        from .sources import internal_dirs

        path = self.profile.source.path

        def look():
            try:
                check_source_path(path, internal_dirs(self.store))
            except ForbiddenSource as exc:
                raise StepFailed(str(exc)) from None
            if not os.path.exists(path):
                raise StepFailed(tr("{path} n'existe pas sur ce serveur", path=path),
                                 tr('Vérifier le chemin, et que le partage NFS est bien monté (df -h, mount | grep nfs).'))
            if not os.path.isdir(path):
                raise StepFailed(tr("{path} n'est pas un répertoire", path=path))
            if not os.access(path, os.R_OK | os.X_OK):
                raise StepFailed(tr("{path} : lecture refusée pour l'utilisateur du service", path=path),
                                 tr("Le service tourne sous l'utilisateur any2s3 : lui donner le droit de lecture (groupe, ACL, ou export NFS sans root_squash pour ce compte)."))
            n = 0
            with os.scandir(path) as it:
                for _ in it:
                    n += 1
                    if n >= 10000:
                        break
            return n

        try:
            n = _with_timeout(look, SOURCE_TIMEOUT)
        except TimeoutError:
            raise StepFailed(tr('{path} ne répond pas en {SOURCE_TIMEOUT:.0f} s', path=path, SOURCE_TIMEOUT=SOURCE_TIMEOUT),
                             tr('Montage NFS bloqué ? Vérifier que le serveur NFS répond (showmount -e, ping) ; un montage « hard » attend indéfiniment le serveur.'))
        mount = _mount_of(path)
        where = ""
        if mount:
            mnt, fstype, src = mount
            where = tr('{fstype} monté depuis {src}', fstype=fstype, src=src) if fstype.startswith("nfs") or ":" in src else tr('disque local ({fstype})', fstype=fstype)
        count = tr('plus de 10 000 éléments') if n >= 10000 else tr('{n} élément(s)', n=n)
        detail = tr('{count} au premier niveau', count=count) + (f" · {where}" if where else "")
        if n == 0:
            return "warn", detail, tr("Répertoire vide : il n'y a rien à copier (mauvais chemin, ou partage non monté ?).")
        return "ok", detail

    def _check_source_s3(self):
        """Bucket source : joignable, listable, et un objet lisible (droits s3:ListBucket et s3:GetObject)."""
        from .s3client import make_client

        loc = self.profile.source.s3
        where = loc.endpoint or f"AWS {loc.region}"
        if loc.endpoint:
            host = urlsplit(loc.endpoint).hostname or ""
            if urlsplit(loc.endpoint).scheme not in ("http", "https") or not host:
                raise StepFailed(tr('adresse du S3 source invalide : {loc_endpoint}', loc_endpoint=loc.endpoint),
                                 tr('Forme attendue : https://s3.exemple.local ou http://10.0.0.5:9000'))
        try:
            client = make_client(self.profile, self.store, location=loc, max_connections=2,
                                 connect_timeout=NET_TIMEOUT, read_timeout=15, max_attempts=1)
        except (KeyError, ValueError) as exc:
            raise StepFailed(tr('identifiants de la source : {strip}', strip=str(exc).strip(chr(39) + chr(34))),
                             tr('Créer le secret dans Administration › Secrets, ou en choisir un autre dans le champ « Identifiants » de la source.'))

        def look():
            resp = client.list_objects_v2(Bucket=loc.bucket, Prefix=loc.prefix, MaxKeys=1000)
            objs = [o for o in resp.get("Contents", []) or [] if not o["Key"].endswith("/")]
            sample = None
            if objs:
                o = objs[0]
                if o.get("Size"):
                    client.get_object(Bucket=loc.bucket, Key=o["Key"], Range="bytes=0-0")["Body"].close()
                else:
                    client.head_object(Bucket=loc.bucket, Key=o["Key"])
                sample = o["Key"]
            return len(objs), bool(resp.get("IsTruncated")), sample

        try:
            n, more, sample = _with_timeout(look, NET_TIMEOUT * 2 + 15)
        except TimeoutError:
            raise StepFailed(tr('le S3 source ({where}) ne répond pas', where=where),
                             tr("Vérifier l'adresse et le port, et depuis ce serveur : curl -v <adresse>. Un proxy est-il nécessaire pour le joindre ?"))
        except Exception as exc:  # noqa: BLE001
            code = _error_code(exc)
            if not code:
                raise StepFailed(tr('S3 source injoignable ({where}) : {err}', where=where, err=describe(exc)),
                                 tr("Vérifier l'adresse, le port et le pare-feu depuis ce serveur (curl -v <adresse>), et le proxy si le S3 source est derrière un proxy."))
            failed = self._s3_error(exc, tr('lire le bucket source'), bucket=loc.bucket)
            raise StepFailed(tr('source : {detail}', detail=failed.detail), failed.hint)
        what = tr('sous « {prefix} »', prefix=loc.prefix) if loc.prefix else tr('dans le bucket')
        if n == 0:
            return "warn", tr('« {loc_bucket} » ({where}) accessible, mais aucun objet {what}', loc_bucket=loc.bucket, where=where, what=what), \
                tr('Rien à copier : vérifier le bucket et le préfixe de la source.')
        count = tr('plus de 1 000 objets') if more else f"{n} objet(s)"
        return "ok", tr('« {loc_bucket} » ({where}) · {count} {what} · lecture vérifiée sur « {sample} »', loc_bucket=loc.bucket, where=where, count=count, what=what, sample=sample)

    # ------------------------------------------------------------------ adresse
    def _check_endpoint(self):
        dest = self.profile.destination
        aws = not dest.endpoint
        url = dest.endpoint or f"https://s3.{dest.region}.amazonaws.com"
        u = urlsplit(url.strip())
        if u.scheme not in ("http", "https"):
            raise StepFailed(tr("« {url} » : l'adresse doit commencer par http:// ou https://", url=url),
                             tr('Exemples : https://s3.mondomaine.fr ou http://10.0.0.5:8000'))
        if not u.hostname:
            raise StepFailed(tr('« {url} » : nom de machine absent', url=url))
        try:
            port = u.port or (443 if u.scheme == "https" else 80)
        except ValueError:
            raise StepFailed(tr('« {url} » : numéro de port invalide', url=url))
        self._scheme, self._host, self._port = u.scheme, u.hostname, port
        self._loopback = _is_loopback(u.hostname)
        detail = f"{u.scheme}://{u.hostname}:{port}"
        if aws:
            detail += tr(' (Amazon S3, région {dest_region})', dest_region=dest.region)
        elif self._loopback:
            detail += tr(' (ce serveur lui-même)')
        path = u.path.strip("/")
        if path:
            hint = tr("L'endpoint ne doit contenir que l'adresse du service : le bucket se renseigne dans son propre champ.")
            if path.split("/")[0] == dest.bucket:
                return "warn", tr('{detail} · le chemin « /{path} » contient le nom du bucket', detail=detail, path=path), hint
            return "warn", tr("{detail} · chemin « /{path} » ajouté à l'adresse", detail=detail, path=path), hint
        return "ok", detail

    # ------------------------------------------------------------------ proxy
    _proxy: str | None = None

    def _check_proxy(self):
        from .s3client import host_bypasses_proxy, proxy_for

        net = self.profile.network
        if not net.proxy:
            return "skip", tr('aucun proxy configuré : connexion directe')
        if host_bypasses_proxy(self._host, net.no_proxy):
            return "skip", tr('{self__host} est dans « Sans proxy pour » : connexion directe', self__host=self._host)
        try:
            self._proxy = proxy_for(self.profile, self.store)
        except Exception as exc:  # noqa: BLE001
            raise StepFailed(tr('identifiant proxy : {exc}', exc=exc), tr('Vérifier le secret choisi dans « Identifiant proxy ».'))
        u = urlsplit(self._proxy)
        if not u.hostname:
            raise StepFailed(tr('adresse de proxy invalide : {net_proxy}', net_proxy=net.proxy), "Exemple : http://proxy.mondomaine.fr:8080")
        self._proxy_host, self._proxy_port = u.hostname, u.port or (443 if u.scheme == "https" else 80)
        self._proxy_auth = None
        if u.username:
            from urllib.parse import unquote

            raw = f"{unquote(u.username)}:{unquote(u.password or '')}".encode()
            self._proxy_auth = "Basic " + base64.b64encode(raw).decode()
        try:
            sock = _with_timeout(lambda: socket.create_connection((self._proxy_host, self._proxy_port),
                                                                  timeout=NET_TIMEOUT), NET_TIMEOUT + 1)
            sock.close()
        except (TimeoutError, socket.timeout):
            raise StepFailed(tr('le proxy {self__proxy_host}:{self__proxy_port} ne répond pas en {NET_TIMEOUT:.0f} s', self__proxy_host=self._proxy_host, self__proxy_port=self._proxy_port, NET_TIMEOUT=NET_TIMEOUT),
                             tr('Pare-feu entre ce serveur et le proxy, ou mauvais port.'))
        except socket.gaierror:
            raise StepFailed(tr('nom du proxy inconnu du DNS : {self__proxy_host}', self__proxy_host=self._proxy_host))
        except OSError as exc:
            raise StepFailed(f"proxy {self._proxy_host}:{self._proxy_port} : {exc.strerror or exc}")
        return "ok", f"{self._proxy_host}:{self._proxy_port} joignable" + (tr(' · avec identifiant') if self._proxy_auth else "")

    def _through_proxy(self) -> bool:
        """Endpoint joint à travers le proxy : tunnel CONNECT (https) ou requête relayée (http)."""
        self._skip(["dns", "tcp"], tr('résolution et connexion faites par le proxy'))
        headers = {"Proxy-Authorization": self._proxy_auth} if self._proxy_auth else {}
        if self._scheme != "https":
            self._done("tls", "skip", tr('endpoint en http : connexion non chiffrée (les données circulent en clair)'))
            conn = http.client.HTTPConnection(self._proxy_host, self._proxy_port, timeout=HTTP_TIMEOUT)
            return self._step("http", lambda: self._http_exchange(conn, f"http://{self._host}:{self._port}/", headers))
        t0 = self._start("tls")
        conn = http.client.HTTPSConnection(self._proxy_host, self._proxy_port, timeout=HTTP_TIMEOUT,
                                           context=self._ssl_context())
        conn.set_tunnel(self._host, self._port, headers=headers)
        try:
            conn.connect()
        except OSError as exc:
            err = self._proxy_error(exc)
            self._done("tls", "fail", err.detail, err.hint, t0)
            conn.close()
            return False
        res = self._describe_tls(conn.sock)
        self._done("tls", res[0], res[1], res[2] if len(res) > 2 else "", t0)
        return self._step("http", lambda: self._http_exchange(conn, "/", {}))

    def _proxy_error(self, exc: OSError) -> StepFailed:
        text = str(exc)
        if "407" in text:
            return StepFailed(tr('le proxy demande une authentification (407)'),
                              tr('Créer un secret « Identifiant proxy » et le choisir dans Réseau › Identifiant proxy.'))
        if "403" in text:
            return StepFailed(tr('le proxy refuse cette destination (403)'),
                              tr("Demander l'ouverture de {self__host}:{self__port} sur le proxy, ou ajouter l'endpoint dans « Sans proxy pour » s'il est interne.", self__host=self._host, self__port=self._port))
        if isinstance(exc, ssl.SSLError):
            return self._tls_error(exc)
        return StepFailed(tr('tunnel via le proxy impossible : {text}', text=text),
                          tr("Si le S3 est interne, l'ajouter dans « Sans proxy pour » (ex. 10.0.0.0/8, *.mondomaine.fr)."))

    # ------------------------------------------------------------------ réseau direct
    def _check_dns(self):
        try:
            ipaddress.ip_address(self._host.strip("[]"))
            self._addrs = [self._host.strip("[]")]
            return "ok", tr('adresse IP : pas de résolution DNS nécessaire')
        except ValueError:
            pass
        try:
            infos = _with_timeout(lambda: socket.getaddrinfo(self._host, self._port, type=socket.SOCK_STREAM),
                                  NET_TIMEOUT)
        except TimeoutError:
            raise StepFailed(tr('le DNS ne répond pas en {NET_TIMEOUT:.0f} s pour {self__host}', NET_TIMEOUT=NET_TIMEOUT, self__host=self._host),
                             tr('Vérifier les serveurs DNS de ce serveur (/etc/resolv.conf, nmcli).'))
        except socket.gaierror:
            raise StepFailed(tr('{self__host} : nom inconnu du DNS', self__host=self._host),
                             tr("Vérifier l'orthographe, le domaine DNS, ou utiliser l'adresse IP du S3."))
        addrs: list[str] = []
        for info in infos:
            ip = info[4][0]
            if ip not in addrs:
                addrs.append(ip)
        self._addrs = addrs
        return "ok", f"{self._host} → {', '.join(addrs[:4])}" + (" …" if len(addrs) > 4 else "")

    def _check_tcp(self):
        errors = []
        for ip in self._addrs[:3]:
            try:
                sock = socket.create_connection((ip, self._port), timeout=NET_TIMEOUT)
                sock.close()
                self._ip = ip
                return "ok", tr('port {self__port} ouvert sur {ip}', self__port=self._port, ip=ip)
            except socket.timeout:
                errors.append(("timeout", ip))
            except ConnectionRefusedError:
                errors.append(("refused", ip))
            except OSError as exc:
                errors.append((exc.strerror or str(exc), ip))
        kind, ip = errors[0]
        extra = (" " + tr(LOOPBACK_HINT)) if self._loopback else ""
        if kind == "refused":
            raise StepFailed(tr('port {self__port} fermé sur {ip} : connexion refusée', self__port=self._port, ip=ip),
                             tr("La machine répond mais aucun service n'écoute sur le port {self__port}. Vérifier le port de l'endpoint (souvent 443, 80, 8000 ou 9000) et que le service S3 est démarré.", self__port=self._port) + extra)
        if kind == "timeout":
            raise StepFailed(tr('aucune réponse de {ip}:{self__port} en {NET_TIMEOUT:.0f} s', ip=ip, self__port=self._port, NET_TIMEOUT=NET_TIMEOUT),
                             tr("Un pare-feu filtre probablement ce port (sur ce serveur : firewall-cmd --list-all ; sur le réseau ; ou sur le S3), ou la route est absente. Si l'accès sort par un proxy, le renseigner dans Réseau.") + extra)
        raise StepFailed(f"{ip}:{self._port} injoignable : {kind}",
                         tr("Pas de route vers cette adresse : vérifier la passerelle, le VLAN, ou l'adresse du S3.") + extra)

    def _ssl_context(self) -> ssl.SSLContext:
        dest = self.profile.destination
        if not dest.verify_tls:
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            return ctx
        return ssl.create_default_context(cafile=dest.ca_bundle or None)

    def _tls_error(self, exc: Exception) -> StepFailed:
        msg = getattr(exc, "verify_message", "") or str(exc)
        if isinstance(exc, ssl.SSLCertVerificationError):
            if "hostname" in msg.lower() or "match" in msg.lower():
                return StepFailed(tr('le certificat ne correspond pas au nom {self__host} ({msg})', self__host=self._host, msg=msg),
                                  tr("Utiliser dans l'endpoint le nom présent dans le certificat (pas l'adresse IP), ou faire réémettre le certificat avec ce nom."))
            if "expired" in msg.lower():
                return StepFailed(tr('certificat expiré ({msg})', msg=msg), tr('Le certificat du S3 doit être renouvelé.'))
            return StepFailed(tr('certificat non reconnu ({msg})', msg=msg),
                              tr('Certificat émis par une autorité interne : indiquer son fichier dans « Certificat de CA interne » (ex. /etc/pki/tls/certs/ca-interne.pem). En test seulement : désactiver la vérification TLS (verify_tls: false).'))
        low = msg.lower()
        if "wrong version" in low or "unknown protocol" in low or "record layer" in low or "packet length" in low:
            return StepFailed(tr('ce port ne parle pas HTTPS'),
                              tr('Le service sur le port {self__port} répond en clair : essayer http:// au lieu de https://.', self__port=self._port))
        if isinstance(exc, (socket.timeout, TimeoutError)):
            return StepFailed(tr('pas de réponse TLS en {NET_TIMEOUT:.0f} s', NET_TIMEOUT=NET_TIMEOUT),
                              tr('Le port est ouvert mais le service ne répond pas : mauvais port, ou service saturé.'))
        return StepFailed(tr('échec TLS : {msg}', msg=msg))

    def _describe_tls(self, ssock) -> tuple:
        version = ssock.version() or "TLS"
        if not self.profile.destination.verify_tls:
            return ("warn", tr('{version} · certificat non vérifié (vérification TLS désactivée)', version=version),
                    tr('Acceptable en test seulement : en production, fournir la CA interne et réactiver la vérification.'))
        cert = ssock.getpeercert() or {}
        cn = ""
        for rdn in cert.get("subject", ()):
            for k, v in rdn:
                if k == "commonName":
                    cn = v
        not_after = cert.get("notAfter")
        detail = tr('{version} · certificat valide', version=version) + (tr(' pour {cn}', cn=cn) if cn else "")
        if not_after:
            try:
                exp = datetime.fromtimestamp(ssl.cert_time_to_seconds(not_after), tz=timezone.utc)
                days = (exp - datetime.now(timezone.utc)).days
                detail += tr(' · expire le {exp:%d/%m/%Y}', exp=exp)
                if days < 30:
                    return "warn", detail + tr(' (dans {days} jours)', days=days), tr('Faire renouveler le certificat du S3 bientôt.')
            except (ValueError, OverflowError):
                pass
        return ("ok", detail)

    def _check_tls(self):
        if self._scheme != "https":
            return "skip", tr('endpoint en http : connexion non chiffrée (les données circulent en clair)')
        ip = getattr(self, "_ip", self._host)
        ctx = self._ssl_context()
        try:
            raw = socket.create_connection((ip, self._port), timeout=NET_TIMEOUT)
            try:
                ssock = ctx.wrap_socket(raw, server_hostname=self._host)
            except BaseException:
                raw.close()
                raise
        except (ssl.SSLError, socket.timeout, TimeoutError, OSError) as exc:
            raise self._tls_error(exc)
        try:
            return self._describe_tls(ssock)
        finally:
            ssock.close()

    def _check_http(self):
        if self._scheme == "https":
            conn = http.client.HTTPSConnection(self._host, self._port, timeout=HTTP_TIMEOUT, context=self._ssl_context())
        else:
            conn = http.client.HTTPConnection(self._host, self._port, timeout=HTTP_TIMEOUT)
        return self._http_exchange(conn, "/", {})

    def _http_exchange(self, conn, target: str, headers: dict):
        """Requête anonyme GET / : un service S3 répond en XML (souvent 403 AccessDenied)."""
        try:
            conn.request("GET", target, headers={"Host": f"{self._host}:{self._port}", **headers})
            resp = conn.getresponse()
            body = resp.read(65536)
        except (socket.timeout, TimeoutError):
            raise StepFailed(tr("le service n'a pas répondu en {HTTP_TIMEOUT:.0f} s", HTTP_TIMEOUT=HTTP_TIMEOUT),
                             tr('Le port est ouvert mais rien ne répond : mauvais port, ou service S3 arrêté/saturé.'))
        except http.client.BadStatusLine:
            hint = tr('Ce port attend peut-être du HTTPS : essayer https://.') if self._scheme == "http" else ""
            raise StepFailed(tr("réponse illisible : ce n'est pas un service HTTP"), hint)
        except ssl.SSLError as exc:
            raise self._tls_error(exc)
        except ConnectionResetError:
            hint = tr('Ce port attend peut-être du HTTPS : essayer https://.') if self._scheme == "http" else ""
            raise StepFailed(tr('connexion coupée par le service'), hint)
        except OSError as exc:
            raise self._proxy_error(exc) if self._proxy else StepFailed(tr('requête HTTP impossible : {exc}', exc=exc))
        finally:
            conn.close()
        text = body.decode("utf-8", "replace")
        server = resp.getheader("Server") or ""
        is_s3 = bool(resp.getheader("x-amz-request-id") or resp.getheader("x-amz-id-2")
                     or "<Error>" in text or "ListAllMyBucketsResult" in text or "s3.amazonaws.com/doc" in text)
        code = ""
        if "<Code>" in text:
            code = text.split("<Code>", 1)[1].split("</Code>", 1)[0][:60]
        detail = f"HTTP {resp.status}" + (f" {code}" if code else "") + (tr(' · serveur {server}', server=server) if server else "")
        status, hint = "ok", ""
        if self._proxy and resp.status == 407:
            raise StepFailed(tr('le proxy demande une authentification (407)'),
                             tr('Créer un secret « Identifiant proxy » et le choisir dans Réseau › Identifiant proxy.'))
        if not is_s3:
            ctype = resp.getheader("Content-Type") or "?"
            status = "warn"
            detail = tr('HTTP {resp_status} ({ctype}) · ne ressemble pas à une API S3', resp_status=resp.status, ctype=ctype) + (tr(' · serveur {server}', server=server) if server else "")
            hint = (tr("Le port répond, mais pas comme un service S3 (page web ?). Vérifier le port : l'API S3 et la console d'administration sont souvent sur des ports différents (ex. MinIO : 9000 pour l'API, 9001 pour la console)."))
        date = resp.getheader("Date")
        if date:
            try:
                skew = abs((datetime.now(timezone.utc) - parsedate_to_datetime(date)).total_seconds())
                if skew > 300:
                    status = "warn"
                    detail += tr(' · horloge décalée de {int} min', int=int(skew // 60))
                    hint = (tr("L'horloge de ce serveur et celle du S3 diffèrent de plus de 5 minutes : S3 refusera les requêtes signées (RequestTimeTooSkewed). Vérifier la synchronisation NTP : chronyc tracking."))
            except (TypeError, ValueError):
                pass
        return status, detail, hint

    # ------------------------------------------------------------------ S3
    def _check_credentials(self):
        from ..secrets import resolve_s3_credentials

        ref = self.profile.destination.credentials
        try:
            creds = resolve_s3_credentials(ref, self.store)
        except KeyError as exc:
            raise StepFailed(str(exc).strip("'\""), tr('Créer le secret dans Administration › Secrets, ou en choisir un autre dans le champ « Identifiants » du profil.'))
        except ValueError as exc:
            text = str(exc)
            raise StepFailed(text.split(". ")[0], text.split(". ", 1)[1] if ". " in text else "")
        if creds is not None:
            src = tr("variables d'environnement du service") if ref == "env" else tr('coffre chiffré « {v} »', v=ref[4:])
            return "ok", tr('{src} · access key {key}', src=src, key=_mask(creds.access_key))
        if self.client_factory:
            return "ok", tr('chaîne AWS par défaut')
        import boto3

        found = boto3.session.Session().get_credentials()
        if found is None:
            raise StepFailed(tr('aucun identifiant S3 trouvé (chaîne AWS par défaut vide)'),
                             tr('Enregistrer les clés dans Administration › Secrets (type « Clés S3 »), puis les choisir dans le champ « Identifiants » du profil.'))
        return "ok", tr('chaîne AWS par défaut ({found_method}) · access key {mask}', found_method=found.method, mask=_mask(found.access_key))

    def _s3(self):
        if self._client is None:
            from .s3client import make_client

            if self.client_factory:
                self._client = self.client_factory(self.profile)
            else:
                self._client = make_client(self.profile, self.store, max_connections=4,
                                           connect_timeout=NET_TIMEOUT, read_timeout=20, max_attempts=2)
        return self._client

    _bucket_fatal = False

    def _s3_error(self, exc: Exception, action: str, bucket: str | None = None) -> StepFailed:
        code = _error_code(exc)
        bucket = bucket or self.profile.destination.bucket
        hints = {
            "NoSuchBucket": (tr("le bucket « {bucket} » n'existe pas sur ce stockage", bucket=bucket),
                             tr('Créer le bucket, ou corriger son nom (sensible à la casse).')),
            "AccessDenied": (tr('accès refusé ({action})', action=action),
                             tr("Les clés sont reconnues mais n'ont pas ce droit sur le bucket (politique du bucket ou du compte), ou le bucket appartient à un autre compte.")),
            "InvalidAccessKeyId": (tr('access key inconnue du stockage'),
                                   tr("Vérifier le secret choisi dans « Identifiants » (Administration › Secrets) : clé d'un autre compte ou d'un autre stockage ?")),
            "SignatureDoesNotMatch": (tr("signature refusée : la secret key ne correspond pas à l'access key"),
                                      tr('Ressaisir la secret key du secret (Administration › Secrets).')),
            "RequestTimeTooSkewed": (tr('horloge de ce serveur trop décalée par rapport au S3'),
                                     tr('Vérifier la synchronisation NTP : chronyc tracking.')),
            "AuthorizationHeaderMalformed": (tr('région refusée par le stockage'),
                                             tr('Renseigner la région du bucket dans le champ Région (ex. eu-west-3).')),
            "PermanentRedirect": (tr('le bucket est dans une autre région'),
                                  tr('Renseigner la région du bucket dans le champ Région.')),
            "InvalidBucketName": (tr('nom de bucket refusé : {bucket}', bucket=bucket), tr('Vérifier le nom du bucket.')),
        }
        if code in hints:
            if code in ("NoSuchBucket", "InvalidAccessKeyId", "SignatureDoesNotMatch", "RequestTimeTooSkewed",
                        "AuthorizationHeaderMalformed", "PermanentRedirect", "InvalidBucketName"):
                self._bucket_fatal = True
            return StepFailed(*hints[code])
        if not code:
            self._bucket_fatal = True
            return StepFailed(describe(exc), tr('Le service ne répond pas comme prévu aux requêtes S3 : voir les étapes réseau ci-dessus.'))
        return StepFailed(describe(exc))

    def _check_bucket(self):
        p = self.profile.destination
        try:
            resp = self._s3().list_objects_v2(Bucket=p.bucket, MaxKeys=1, Prefix=p.prefix)
        except Exception as exc:  # noqa: BLE001
            raise self._s3_error(exc, tr('lister le bucket'))
        where = tr('sous « {prefix} »', prefix=p.prefix) if p.prefix else tr('dans le bucket')
        content = tr('contient déjà des objets {where}', where=where) if resp.get("KeyCount") else tr("aucun objet {where} pour l'instant", where=where)
        return "ok", tr('« {bucket} » accessible · {content}', bucket=p.bucket, content=content)

    def _check_write(self):
        dest = self.profile.destination
        key = f"{dest.prefix}.any2s3-test-{uuid.uuid4().hex}"
        body = os.urandom(1024)
        md5 = hashlib.md5(body).digest()
        sha = hashlib.sha256(body).hexdigest()
        s3 = self._s3()
        try:
            resp = s3.put_object(Bucket=dest.bucket, Key=key, Body=body, ContentMD5=base64.b64encode(md5).decode(),
                                 Metadata={"sha256": sha, "mtime": "0.000000000"})
        except Exception as exc:  # noqa: BLE001
            err = self._s3_error(exc, tr('écrire un objet'))
            if _error_code(exc) == "AccessDenied":
                err.hint = tr("Droit d'écriture (s3:PutObject) manquant : la copie échouera sur chaque fichier.")
            raise err
        notes, status, hint = [tr('écriture OK')], "ok", ""
        etag = resp.get("ETag", "").strip('"')
        if etag == md5.hex():
            notes.append(tr('ETag = MD5 (intégrité contrôlée)'))
        else:
            status = "warn"
            notes.append(f"ETag ≠ MD5 ({etag[:16]}…)")
            hint = (tr('Le stockage chiffre probablement les objets (SSE) : désactiver le contrôle ETag du profil (copy.check_etag: false). Le SHA-256 reste vérifié.'))
        try:
            head = s3.head_object(Bucket=dest.bucket, Key=key)
            meta = {k.lower(): v for k, v in head.get("Metadata", {}).items()}
            if meta.get("sha256") == sha:
                notes.append(tr('métadonnées conservées'))
            else:
                status = "warn"
                notes.append(tr('métadonnées x-amz-meta perdues'))
                hint = (tr("Le stockage ne conserve pas les métadonnées : la date d'origine et le SHA-256 ne seront pas stockés avec les objets, et la reprise comparera seulement les tailles."))
        except Exception as exc:  # noqa: BLE001
            status = "warn"
            notes.append(tr('relecture impossible ({describe})', describe=describe(exc)))
        try:
            s3.delete_object(Bucket=dest.bucket, Key=key)
            notes.append(tr('objet de test supprimé'))
        except Exception as exc:  # noqa: BLE001
            status = "warn"
            notes.append(tr('objet de test non supprimé'))
            hint = tr('Droit s3:DeleteObject manquant ({describe}) : supprimer « {key} » à la main.', describe=describe(exc), key=key)
        return status, " · ".join(notes), hint

    def _check_multipart(self):
        dest = self.profile.destination
        key = f"{dest.prefix}.any2s3-test-{uuid.uuid4().hex}.mpu"
        try:
            up = self._s3().create_multipart_upload(Bucket=dest.bucket, Key=key)
            self._s3().abort_multipart_upload(Bucket=dest.bucket, Key=key, UploadId=up["UploadId"])
        except Exception as exc:  # noqa: BLE001
            err = self._s3_error(exc, tr('envoi multipart'))
            err.hint = (err.hint + " " if err.hint else "") + (
                tr('Les fichiers de plus de {self_profile_copy__multipart_threshold} seront refusés.', self_profile_copy__multipart_threshold=self.profile.copy_.multipart_threshold))
            raise err
        from ..units import parse_size

        seuil = human_size(parse_size(self.profile.copy_.multipart_threshold))
        return "ok", tr('autorisé (utilisé pour les fichiers de plus de {seuil})', seuil=seuil)


# ------------------------------------------------------------------ compatibilité
@dataclass
class Check:
    name: str
    ok: bool
    detail: str = ""


def probe(profile, client=None, store=None) -> list[Check]:
    """Ancienne interface (liste de contrôles) : toutes les étapes, sauf celles ignorées."""
    factory = (lambda _p: client) if client is not None else None
    pr = Probe(profile, store, client_factory=factory)
    pr.run()
    return [Check(s.label, s.status in ("ok", "warn"), s.detail) for s in pr.steps if s.status != "skip"]
