"""Construction du client S3 : endpoint, clés, proxy, CA, et réglages de robustesse."""

from __future__ import annotations

from any2s3.i18n import tr

import fnmatch
import ipaddress
import logging
from urllib.parse import quote, urlsplit, urlunsplit

import boto3
from botocore.config import Config

from ..profiles.model import Profile, S3Location
from ..secrets import SecretStore, resolve_proxy_credentials, resolve_s3_credentials

log = logging.getLogger(__name__)


def host_bypasses_proxy(host: str, no_proxy: list[str]) -> bool:
    """Vrai si `host` correspond à une exception : nom exact, *.domaine, .domaine ou CIDR."""
    host = host.lower().strip("[]")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    for raw in no_proxy:
        pat = raw.strip().lower()
        if not pat:
            continue
        if pat == "*":
            return True
        if ip is not None and "/" in pat:
            try:
                if ip in ipaddress.ip_network(pat, strict=False):
                    return True
            except ValueError:
                pass
            continue
        if pat.startswith("."):
            if host.endswith(pat) or host == pat[1:]:
                return True
        elif "*" in pat or "?" in pat:
            if fnmatch.fnmatchcase(host, pat):
                return True
        elif host == pat:
            return True
    return False


def _proxy_url(url: str, creds: tuple[str, str] | None) -> str:
    if not creds:
        return url
    parts = urlsplit(url)
    netloc = f"{quote(creds[0], safe='')}:{quote(creds[1], safe='')}@{parts.hostname}"
    if parts.port:
        netloc += f":{parts.port}"
    return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))


def proxy_for(profile: Profile, store: SecretStore, location: S3Location | None = None) -> str | None:
    """Proxy à utiliser pour joindre `location` (la destination par défaut, ou une source S3)."""
    net = profile.network
    if not net.proxy:
        return None
    loc = location or profile.destination
    endpoint = loc.endpoint or f"https://s3.{loc.region}.amazonaws.com"
    host = urlsplit(endpoint).hostname or ""
    if host_bypasses_proxy(host, net.no_proxy):
        log.info(tr('endpoint %s dans no_proxy : connexion directe'), host)
        return None
    return _proxy_url(net.proxy, resolve_proxy_credentials(net.proxy_credentials, store, net.proxy))


def make_client(profile: Profile, store: SecretStore, *, max_connections: int | None = None,
                connect_timeout: float | None = None, read_timeout: float | None = None,
                max_attempts: int | None = None, location: S3Location | None = None):
    """Client S3 du profil, vers la destination (par défaut) ou vers `location` (source S3).
    Les délais et essais peuvent être raccourcis (test de connexion)."""
    dest, net, cp = (location or profile.destination), profile.network, profile.copy_
    proxy = proxy_for(profile, store, dest)
    kwargs = dict(
        region_name=dest.region,
        connect_timeout=connect_timeout or net.connect_timeout,
        read_timeout=read_timeout or net.read_timeout,
        retries={"mode": "standard", "max_attempts": max_attempts or (cp.retries + 1)},
        max_pool_connections=max_connections or (cp.workers * cp.part_concurrency + 8),
        # Content-MD5 garantit l'intégrité de chaque envoi ; inutile de relire le corps pour le signer.
        s3={"addressing_style": dest.addressing_style, "payload_signing_enabled": False},
        tcp_keepalive=True,
    )
    if proxy:
        kwargs["proxies"] = {"http": proxy, "https": proxy}
        if dest.ca_bundle:
            kwargs["proxies_config"] = {"proxy_ca_bundle": dest.ca_bundle}
    try:
        # botocore >= 1.36 ajoute par défaut des sommes CRC que beaucoup de stockages
        # compatibles S3 (dont des versions de Scality) refusent : on ne les envoie que si requis.
        config = Config(request_checksum_calculation="when_required",
                        response_checksum_validation="when_required", **kwargs)
    except TypeError:
        config = Config(**kwargs)

    creds = resolve_s3_credentials(dest.credentials, store)
    session_kwargs = {}
    if creds:
        session_kwargs = dict(aws_access_key_id=creds.access_key, aws_secret_access_key=creds.secret_key,
                              aws_session_token=creds.session_token)
    session = boto3.session.Session(**session_kwargs)
    verify: bool | str = dest.ca_bundle if (dest.verify_tls and dest.ca_bundle) else dest.verify_tls
    return session.client("s3", endpoint_url=dest.endpoint, config=config, verify=verify)
