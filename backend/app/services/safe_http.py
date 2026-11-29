"""SSRF-safe outbound HTTP client with DNS pinning, redirect validation, and size caps."""

from __future__ import annotations

import ipaddress
import json
import logging
import socket
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urljoin, urlsplit, urlunsplit

import requests
import urllib3
import urllib3.connection
import urllib3.connectionpool
import urllib3.util.connection
from requests.adapters import HTTPAdapter

from app.config import settings

logger = logging.getLogger(__name__)

USER_AGENT = "InfoSurfBot/1.0 (+https://github.com/infosurf/infosurf)"
DEFAULT_ALLOWED_PORTS: frozenset[int] = frozenset({80, 443})
WEB_ALLOWED_CONTENT_TYPES: frozenset[str] = frozenset(
    {
        "text/html",
        "application/xhtml+xml",
        "text/plain",
        "text/xml",
        "application/xml",
    }
)
_REDIRECT_STATUSES: frozenset[int] = frozenset({301, 302, 303, 307, 308})
_BLOCKED_HOSTNAMES: frozenset[str] = frozenset(
    {"localhost", "localhost.localdomain", "metadata.google.internal"}
)
_BLOCKED_SUFFIXES: tuple[str, ...] = (".localhost", ".local", ".internal")
_CGNAT_NETWORK = ipaddress.ip_network("100.64.0.0/10")
_ULA_NETWORK = ipaddress.ip_network("fc00::/7")
_METADATA_IPS: frozenset[ipaddress.IPv4Address | ipaddress.IPv6Address] = frozenset(
    {
        ipaddress.ip_address("169.254.169.254"),
        ipaddress.ip_address("fd00:ec2::254"),
    }
)


class SafeHTTPError(ValueError):
    """Base error raised when an outbound fetch violates security or fetch policies."""


class SSRFBlockedError(SafeHTTPError):
    """Raised when a URL resolves to or targets a forbidden host, port, scheme, or IP."""


class ResponseTooLargeError(SafeHTTPError):
    """Raised when an outbound response exceeds the configured byte limit."""


class UnsupportedContentError(SafeHTTPError):
    """Raised when an outbound response has a disallowed MIME type."""


@dataclass(slots=True)
class SafeResponse:
    """In-memory buffered HTTP response bounded by max_bytes."""

    status_code: int
    url: str
    headers: dict[str, str]
    content: bytes
    encoding: str | None = None

    @property
    def text(self) -> str:
        """Decode content using detected encoding or UTF-8 with replacement."""
        enc = self.encoding or "utf-8"
        try:
            return self.content.decode(enc, errors="replace")
        except (LookupError, UnicodeDecodeError):
            return self.content.decode("utf-8", errors="replace")

    def json(self) -> Any:
        """Parse response payload as JSON."""
        return json.loads(self.content.decode(self.encoding or "utf-8"))


def normalize_url(url: str) -> str:
    """Normalize an HTTP(S) URL for canonical storage and deduplication."""
    raw = url.strip()
    if not raw:
        raise SafeHTTPError("URL must not be empty.")
    if "://" not in raw:
        raw = f"https://{raw}"
    parsed = urlsplit(raw)
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        raise SSRFBlockedError(f"Unsupported URL scheme '{scheme}'. Only http and https are allowed.")
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise SSRFBlockedError("Credentials in URLs are not allowed.")
    if not parsed.hostname:
        raise SSRFBlockedError("URL must include a valid hostname.")

    hostname = parsed.hostname.lower().rstrip(".")
    port = parsed.port
    if (scheme == "http" and port == 80) or (scheme == "https" and port == 443):
        port = None

    netloc = f"[{hostname}]" if ":" in hostname else hostname
    if port is not None:
        netloc = f"{netloc}:{port}"

    path = parsed.path or "/"
    return urlunsplit((scheme, netloc, path, parsed.query, ""))


def validate_ip_address(ip_str: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    """Ensure an IP address is publicly routable and outside all restricted ranges."""
    if "%" in ip_str:
        raise SSRFBlockedError("IPv6 zone identifiers are not allowed.")
    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError as exc:
        raise SSRFBlockedError("Invalid IP address.") from exc

    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        validate_ip_address(str(ip.ipv4_mapped))

    if (
        ip in _METADATA_IPS
        or ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
        or not ip.is_global
        or (isinstance(ip, ipaddress.IPv4Address) and ip in _CGNAT_NETWORK)
        or (isinstance(ip, ipaddress.IPv6Address) and ip in _ULA_NETWORK)
    ):
        raise SSRFBlockedError(f"Access to non-public IP address '{ip}' is blocked.")

    return ip


def _reject_obfuscated_ip_host(hostname: str) -> None:
    """Reject decimal, octal, hex, or shorthand IPv4 host tricks."""
    try:
        ipaddress.ip_address(hostname)
        return
    except ValueError:
        pass

    labels = hostname.split(".")
    if labels and all(part.startswith(("0x", "0X")) or part.isdigit() for part in labels):
        raise SSRFBlockedError("Non-canonical numeric IP hosts are not allowed.")

    try:
        socket.inet_aton(hostname)
    except OSError:
        return
    raise SSRFBlockedError("Obfuscated IPv4 host forms are not allowed.")


def validate_and_resolve_url(
    url: str,
    *,
    allowed_ports: Iterable[int] = DEFAULT_ALLOWED_PORTS,
    allowed_hosts: Iterable[str] | None = None,
) -> tuple[str, str, int, list[str]]:
    """Validate URL syntax/scheme/port/host and resolve DNS strictly to public IPs."""
    raw = url.strip()
    if not raw:
        raise SafeHTTPError("URL must not be empty.")
    if "://" not in raw:
        raw = f"https://{raw}"

    parsed = urlsplit(raw)
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        raise SSRFBlockedError(f"Unsupported URL scheme '{scheme}'. Only http and https are allowed.")
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise SSRFBlockedError("URL userinfo/credentials are not allowed.")

    hostname = (parsed.hostname or "").lower().rstrip(".")
    if not hostname:
        raise SSRFBlockedError("URL must include a hostname.")

    if hostname in _BLOCKED_HOSTNAMES or hostname.endswith(_BLOCKED_SUFFIXES):
        raise SSRFBlockedError(f"Target host '{hostname}' is not allowed.")

    if allowed_hosts is not None:
        normalized_allow = {h.lower().rstrip(".") for h in allowed_hosts}
        if hostname not in normalized_allow:
            raise SSRFBlockedError(f"Host '{hostname}' is not in the allowed host list.")

    port = parsed.port if parsed.port is not None else (443 if scheme == "https" else 80)
    if port not in set(allowed_ports):
        raise SSRFBlockedError(f"Port {port} is not allowed.")

    _reject_obfuscated_ip_host(hostname)

    # Literal IP host check before DNS lookup
    try:
        ipaddress.ip_address(hostname)
        is_ip_literal = True
    except ValueError:
        is_ip_literal = False

    if is_ip_literal:
        ip_obj = validate_ip_address(hostname)
        canonical_url = normalize_url(raw)
        return canonical_url, hostname, port, [str(ip_obj)]

    # DNS resolution and validation of every returned IP
    try:
        addr_infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise SafeHTTPError(f"Could not resolve host '{hostname}'.") from exc

    resolved_ips: list[str] = []
    for _family, _socktype, _proto, _canonname, sockaddr in addr_infos:
        ip_str = str(sockaddr[0])
        validate_ip_address(ip_str)
        if ip_str not in resolved_ips:
            resolved_ips.append(ip_str)

    if not resolved_ips:
        raise SafeHTTPError(f"Host '{hostname}' resolved to no usable addresses.")

    canonical_url = normalize_url(raw)
    return canonical_url, hostname, port, resolved_ips


def _create_pinned_socket(
    conn: urllib3.connection.HTTPConnection,
    pinned_ip: str,
) -> socket.socket:
    """Open a TCP socket to pinned_ip directly while preserving conn.host for HTTP/TLS."""
    port = int(conn.port or 0)
    try:
        sock = urllib3.util.connection.create_connection(
            (pinned_ip, port),
            conn.timeout,
            source_address=conn.source_address,
            socket_options=conn.socket_options,
        )
    except socket.gaierror as exc:
        raise urllib3.connection.NameResolutionError(conn.host, conn, exc) from exc
    except TimeoutError as exc:
        raise urllib3.connection.ConnectTimeoutError(
            conn,
            f"Connection to {conn.host} timed out. (connect timeout={conn.timeout})",
        ) from exc
    except OSError as exc:
        raise urllib3.connection.NewConnectionError(
            conn,
            f"Failed to establish a new connection: {exc}",
        ) from exc

    sys.audit("http.client.connect", conn, conn.host, port)
    return sock


def _build_pinned_adapter(pinned_ip: str) -> HTTPAdapter:
    """Create a per-request HTTPAdapter that connects directly to pinned_ip."""

    class _PinnedHTTPConnection(urllib3.connection.HTTPConnection):
        _pinned_ip: str = pinned_ip

        def _new_conn(self) -> socket.socket:
            return _create_pinned_socket(self, pinned_ip)

    class _PinnedHTTPSConnection(urllib3.connection.HTTPSConnection):
        _pinned_ip: str = pinned_ip

        def _new_conn(self) -> socket.socket:
            return _create_pinned_socket(self, pinned_ip)

    class _PinnedHTTPPool(urllib3.connectionpool.HTTPConnectionPool):
        ConnectionCls = _PinnedHTTPConnection

    class _PinnedHTTPSPool(urllib3.connectionpool.HTTPSConnectionPool):
        ConnectionCls = _PinnedHTTPSConnection

    class _PinnedAdapter(HTTPAdapter):
        def init_poolmanager(
            self,
            connections: int,
            maxsize: int,
            block: bool = False,
            **pool_kwargs: Any,
        ) -> None:
            super().init_poolmanager(connections, maxsize, block=block, **pool_kwargs)
            self.poolmanager.pool_classes_by_scheme = {
                "http": _PinnedHTTPPool,
                "https": _PinnedHTTPSPool,
            }

    return _PinnedAdapter(max_retries=0)


def _extract_media_type(content_type_header: str | None) -> str:
    """Extract lowercase MIME media type without parameters."""
    if not content_type_header:
        return ""
    return content_type_header.split(";", 1)[0].strip().lower()


def safe_get(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    allowed_ports: Iterable[int] = DEFAULT_ALLOWED_PORTS,
    allowed_hosts: Iterable[str] | None = None,
    allowed_content_types: Iterable[str] | None = None,
    max_bytes: int | None = None,
    max_redirects: int = 3,
    timeout: tuple[float, float] | None = None,
) -> SafeResponse:
    """Perform an SSRF-hardened HTTP GET with manual redirect checks and streamed byte limit."""
    byte_cap = settings.MAX_WEB_BYTES if max_bytes is None else max_bytes
    req_timeout: tuple[float, float] = (
        timeout
        if timeout is not None
        else (
            float(settings.HTTP_CONNECT_TIMEOUT_SECONDS),
            float(settings.HTTP_READ_TIMEOUT_SECONDS),
        )
    )
    allowed_mime_set = (
        {m.strip().lower() for m in allowed_content_types}
        if allowed_content_types is not None
        else None
    )

    merged_headers: dict[str, str] = {"User-Agent": USER_AGENT}
    if headers:
        merged_headers.update(headers)

    current_url = url
    redirects_followed = 0

    while True:
        validated_url, hostname, _port, resolved_ips = validate_and_resolve_url(
            current_url,
            allowed_ports=allowed_ports,
            allowed_hosts=allowed_hosts,
        )
        pinned_ip = resolved_ips[0]
        adapter = _build_pinned_adapter(pinned_ip)

        with requests.Session() as session:
            session.trust_env = False
            session.mount("http://", adapter)
            session.mount("https://", adapter)
            try:
                resp = session.get(
                    validated_url,
                    headers=merged_headers,
                    timeout=req_timeout,
                    allow_redirects=False,
                    stream=True,
                    verify=True,
                )
            except requests.exceptions.SSLError as exc:
                logger.warning("SSL verification failed for host=%s", hostname)
                raise SafeHTTPError(
                    "SSL certificate verification failed for the requested URL."
                ) from exc
            except requests.exceptions.Timeout as exc:
                raise SafeHTTPError("Request timed out while fetching target URL.") from exc
            except requests.exceptions.RequestException as exc:
                raise SafeHTTPError("Failed to fetch the requested URL.") from exc

            try:
                if resp.status_code in _REDIRECT_STATUSES:
                    location = resp.headers.get("Location")
                    if not location:
                        raise SafeHTTPError("Redirect response missing Location header.")
                    if redirects_followed >= max_redirects:
                        raise SafeHTTPError(
                            f"Exceeded maximum redirect hops ({max_redirects})."
                        )
                    redirects_followed += 1
                    current_url = urljoin(validated_url, location.strip())
                    continue

                if resp.status_code >= 400:
                    return SafeResponse(
                        status_code=resp.status_code,
                        url=validated_url,
                        headers=dict(resp.headers),
                        content=b"",
                        encoding=resp.encoding,
                    )

                if allowed_mime_set is not None:
                    media_type = _extract_media_type(resp.headers.get("Content-Type"))
                    if media_type not in allowed_mime_set:
                        raise UnsupportedContentError(
                            f"Unsupported content type '{media_type or 'unknown'}'."
                        )

                content_length = resp.headers.get("Content-Length")
                if content_length is not None:
                    try:
                        if int(content_length) > byte_cap:
                            raise ResponseTooLargeError(
                                f"Response exceeds maximum allowed size of {byte_cap} bytes."
                            )
                    except ValueError:
                        pass

                buf = bytearray()
                for chunk in resp.iter_content(chunk_size=65536):
                    if not chunk:
                        continue
                    buf.extend(chunk)
                    if len(buf) > byte_cap:
                        raise ResponseTooLargeError(
                            f"Response exceeds maximum allowed size of {byte_cap} bytes."
                        )

                resp_headers = dict(resp.headers)
                raw_bytes = bytes(buf)
                encoding = resp.encoding
                if encoding is None or encoding.lower() in ("iso-8859-1", "latin-1"):
                    try:
                        raw_bytes.decode("utf-8")
                        encoding = "utf-8"
                    except UnicodeDecodeError:
                        encoding = resp.encoding or getattr(resp, "apparent_encoding", None) or "utf-8"
                return SafeResponse(
                    status_code=resp.status_code,
                    url=validated_url,
                    headers=resp_headers,
                    content=raw_bytes,
                    encoding=encoding,
                )
            finally:
                resp.close()
