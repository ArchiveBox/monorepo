"""Record complete HTTP exchanges on demand and replay exact repeats for CI."""

import asyncio
import gzip
import hashlib
import io
import ipaddress
import json
import logging
import os
import re
import sqlite3
import socket
import time
import uuid
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

from mitmproxy import http
from mitmproxy.net.http.http1 import assemble_response_head

LOG = logging.getLogger(__name__)
DEFAULT_CACHE_TTL = int(os.environ.get("PROXY_CACHE_TTL", str(72 * 60 * 60)))
MIN_COOKIE_FREE_FRESHNESS = 24 * 60 * 60
BUFFER_SIZE = 4 * 1024 * 1024
# Keep small responses inline to avoid a second connection per hit, but stream
# wheels and larger indexes. Sending several MiB synchronously per cache hit
# stalls other clients' TLS/HTTP processing during concurrent package installs.
INLINE_RESPONSE_LIMIT = 256 * 1024
RELAY_SEND_BUFFER = 128 * 1024
MAX_BUFFERED_REQUEST = 32 * 1024 * 1024
MAX_OBJECT = 1024 * 1024 * 1024
CACHE_SIZE = int(os.environ.get("PROXY_CACHE_SIZE", "100000000000"))
CLIENT_NETS = tuple(
    ipaddress.ip_network(value)
    for value in ("127.0.0.0/8", "192.168.0.0/23", "172.16.0.0/16", "100.64.0.0/10", "::1/128")
)
HOP_HEADERS = {
    b"connection", b"keep-alive", b"proxy-connection", b"proxy-authorization",
    b"proxy-authenticate", b"te", b"trailer", b"transfer-encoding", b"upgrade",
}
REQUEST_CACHE_IGNORED = {b"cache-control", b"pragma", b"content-length"}
SINGLE_RANGE = re.compile(r"bytes=([0-9]{0,19})-([0-9]{0,19})", re.I)
CACHE_AGE = re.compile(r'(?:^|,)\s*(?:s-maxage|max-age)\s*=\s*"?([0-9]{1,12})', re.I)
DRIVE_EXPORT_STATUS_PATH = re.compile(
    r"/v1/exports/[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}", re.I
)
DRIVE_EXPORT_STATUS_MAX = 64 * 1024
ICLOUD_EXPORT_HOST = re.compile(r"(?:p[0-9]+-)?iworkexportws\.icloud\.com", re.I)
IDENTITY_HEADERS = {b"cookie", b"authorization"}
REPRESENTATION_HEADERS = {
    b"accept", b"accept-encoding", b"accept-language", b"available-dictionary", b"content-type",
    b"content-encoding", b"range", b"origin", b"if-match", b"if-none-match", b"if-modified-since",
    b"if-unmodified-since", b"if-range", b"access-control-request-method", b"access-control-request-headers",
}
BROWSER_HEADERS = {
    b"user-agent", b"referer", b"priority", b"sec-fetch-dest", b"sec-fetch-mode", b"sec-fetch-site",
    b"sec-fetch-user", b"sec-ch-ua", b"sec-ch-ua-mobile", b"sec-ch-ua-platform", b"sec-ch-ua-full-version-list",
    b"sec-ch-ua-arch", b"sec-ch-ua-bitness", b"sec-ch-ua-platform-version", b"sec-ch-ua-model",
}
SHARED_CACHE_IGNORED = REQUEST_CACHE_IGNORED | BROWSER_HEADERS | {b"cookie"}


def public_target(request: http.Request) -> bool:
    if request.port not in (80, 443):
        return False
    hostname = request.host.rstrip(".").lower()
    if hostname == "localhost" or hostname.endswith((".localhost", ".local", ".internal", ".home.arpa")):
        return False
    try:
        address = ipaddress.ip_address(hostname)
    except ValueError:
        # The bridge firewall also filters the address actually dialed after DNS.
        return True
    return address.is_global and not address.is_multicast


def allowed(flow: http.HTTPFlow) -> bool:
    address = ipaddress.ip_address(flow.client_conn.peername[0])
    return any(address in network for network in CLIENT_NETS) and public_target(flow.request)


def header_fields(headers, ignored=frozenset()):
    connection_fields = {item.strip().lower().encode("latin-1") for item in headers.get("Connection", "").split(",")}
    return [
        (name.lower(), value)
        for name, value in headers.fields
        if name.lower() not in HOP_HEADERS | connection_fields | ignored
    ]


def fingerprint(request: http.Request, ignored=REQUEST_CACHE_IGNORED, vary=None) -> str:
    # HTTP framing and client cache directives do not select a representation.
    # Keep all other headers, especially cookies, credentials, and conditionals.
    headers = sorted(
        (field for field in header_fields(request.headers, ignored) if vary is None or field[0] in vary),
        key=lambda field: field[0],
    )
    key = hashlib.sha256()
    for field in (request.method.encode(), request.url.encode(), request.raw_content or b"", repr(headers).encode()):
        key.update(len(field).to_bytes(8, "big"))
        key.update(field)
    return key.hexdigest()


def public_asset_prefix(request: http.Request) -> str:
    return "vary:" + fingerprint(request, vary=()) + ":"


def public_asset_variant(request: http.Request, vary) -> str:
    return fingerprint(request, ignored=frozenset(), vary={name.encode("latin-1") for name in vary})


def range_bounds(byte_range, size):
    start, end = byte_range.groups()
    if not start:
        suffix = int(end or "0")
        return (max(0, size - suffix), size - 1) if size and suffix else None
    first = int(start)
    last = min(int(end), size - 1) if end else size - 1
    return (first, last) if first <= last else None


def observe(request: http.Request) -> dict:
    """Log enough to count duplicate requests without logging URLs or headers."""
    url = urlsplit(request.url)
    body = request.raw_content or b""
    base = hashlib.sha256(request.method.encode() + b"\0" + request.url.encode() + b"\0")
    path = hashlib.sha256((url.scheme + "://" + url.netloc + url.path).encode()).hexdigest()[:16]
    request_url = base.hexdigest()[:16]
    base.update(body)
    payload = base.hexdigest()[:16]
    headers = sorted(header_fields(request.headers, REQUEST_CACHE_IGNORED), key=lambda field: field[0])
    base.update(repr([pair for pair in headers if pair[0] in IDENTITY_HEADERS]).encode())
    identity = base.hexdigest()[:16]
    base.update(repr([pair for pair in headers if pair[0] in REPRESENTATION_HEADERS]).encode())
    representation = base.hexdigest()[:16]
    base.update(repr([pair for pair in headers if pair[0].startswith(b"if-") or pair[0] not in BROWSER_HEADERS]).encode())
    return {
        "path": path, "url": request_url, "payload": payload, "identity": identity,
        "representation": representation, "without_browser": base.hexdigest()[:16],
        "cookie_present": any(k == b"cookie" for k, _ in headers),
        "no_store": any(item.strip().lower() == "no-store" for item in request.headers.get("Cache-Control", "").split(",")),
        "query": sorted({key for key, _ in parse_qsl(url.query, keep_blank_values=True) if re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,32}", key)})[:12],
    }


def header_expiry(headers, name="expires"):
    expires = headers.get(name)
    if expires:
        try:
            when = parsedate_to_datetime(expires)
            if when.tzinfo is None:
                when = when.replace(tzinfo=timezone.utc)
            return int(when.timestamp())
        except (ValueError, TypeError, OverflowError):
            pass
    return None


def freshness(response: http.Response) -> int:
    ages = CACHE_AGE.findall(response.headers.get("Cache-Control", ""))
    age = response.headers.get("Age", "")
    remaining = max((int(value) for value in ages), default=0) - (int(age) if age.isdecimal() else 0)
    expires = header_expiry(response.headers)
    if expires is not None:
        remaining = max(remaining, expires - int(time.time()))
    return max(DEFAULT_CACHE_TTL, remaining)


def replay_expiry(method, status, headers, expires):
    # Cache public downloads independently of the control requests that issue
    # short-lived credentials. Replaying the latter past expiry breaks even
    # otherwise cacheable downloads.
    directives = {item.partition("=")[0].strip().lower() for item in headers.get("cache-control", "").split(",")}
    # Private responses that establish a session must reach the origin again.
    # Replaying OneDrive's entry redirect and HTML reissues expired cookies and
    # embedded credentials, so its otherwise public file download returns 401.
    if "private" in directives and "set-cookie" in headers:
        return 0
    if "no-store" in directives:
        if method not in ("GET", "HEAD") or status >= 400:
            return 0
        # Some export entry pages use an explicit past Expires value rather
        # than changing their URL when the embedded session goes stale.
        expiry = header_expiry(headers)
        if expiry is not None:
            expires = min(expires, expiry)
    # Let the registry's CDN serve its mutable index. A second replay cache
    # can hide versions that the release check has already seen on PyPI.
    if headers.get("content-type", "").split(";", 1)[0].startswith("application/vnd.pypi.simple."):
        return 0
    token_expiry = headers.get("x-xet-token-expiration")
    if token_expiry is not None:
        if not re.fullmatch(r"[0-9]{1,12}", token_expiry):
            return 0
        expires = min(expires, int(token_expiry))
    if 300 <= status < 400 and (location := headers.get("location")):
        # Azure signed download redirects (including OCI blobs) may be valid
        # for minutes even when the artifact bytes are cacheable for days.
        try:
            query = dict(parse_qsl(urlsplit(location).query, keep_blank_values=True))
            if "sig" in query and "se" in query:
                deadline = datetime.fromisoformat(query["se"].replace("Z", "+00:00"))
                if deadline.tzinfo is None:
                    return 0
                expires = min(expires, int(deadline.timestamp()))
        except (ValueError, OverflowError, OSError):
            return 0
    return expires


def shared_asset_vary(response: http.Response):
    cache_control = response.headers.get("Cache-Control", "")
    directives = {item.partition("=")[0].strip().lower() for item in cache_control.split(",")}
    vary = {item.strip().lower() for value in response.headers.get_all("Vary") for item in value.split(",") if item.strip()}
    if response.status_code not in (200, 404) or "*" in vary or directives & {"no-cache", "no-store", "private"}:
        return None
    if "public" not in directives:
        if "Set-Cookie" in response.headers:
            return None
        if not any(int(age) >= MIN_COOKIE_FREE_FRESHNESS for age in CACHE_AGE.findall(cache_control)):
            vary.add("cookie")
    # Keep encoding and CORS negotiation explicit even for origins that omit Vary.
    return sorted(vary | {"accept-encoding", "origin", "access-control-request-method", "access-control-request-headers"})


def pending_icloud_export(response: http.Response) -> bool:
    try:
        data = response.json()
    except (TypeError, ValueError):
        return False
    return isinstance(data, dict) and data.get("job_status") in ("PENDING", "SCHEDULED_FOR_DOWNLOAD", "SENT_TO_ACTIVEMQ")


def pending_drive_export(response: http.Response) -> bool:
    if response.status_code != 200 or response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower() != "application/json":
        return False
    content = response.raw_content or b""
    if len(content) > DRIVE_EXPORT_STATUS_MAX:
        return False
    encoding = response.headers.get("Content-Encoding", "identity").strip().lower()
    try:
        if encoding == "gzip":
            with gzip.GzipFile(fileobj=io.BytesIO(content)) as stream:
                content = stream.read(DRIVE_EXPORT_STATUS_MAX + 1)
        elif encoding != "identity":
            return False
        if len(content) > DRIVE_EXPORT_STATUS_MAX:
            return False
        data = json.loads(content)
    except (ValueError, OSError, EOFError):
        return False
    job = data.get("exportJob") if isinstance(data, dict) else None
    return isinstance(job, dict) and job.get("status") == "QUEUED"


def pending_export_response(flow: http.HTTPFlow, response: http.Response) -> bool:
    if flow.metadata.get("icloud_export_poll"):
        return pending_icloud_export(response)
    if flow.metadata.get("drive_export_poll"):
        return pending_drive_export(response)
    return False


def export_status_limit(flow: http.HTTPFlow) -> int:
    if flow.metadata.get("icloud_export_poll"):
        return BUFFER_SIZE
    if flow.metadata.get("drive_export_poll"):
        return DRIVE_EXPORT_STATUS_MAX
    return -1


def result(flow: http.HTTPFlow, outcome: str) -> None:
    host, method = flow.metadata.get("destination", (flow.request.host, flow.request.method))
    status = flow.response.status_code if flow.response else 0
    summary = {
        "result": outcome, "host": host, "method": method, "status": status,
        "listener_port": flow.client_conn.sockname[1],
    }
    summary.update(flow.metadata.get("observation", {}))
    if flow.metadata.get("range_from_full"):
        summary["range_from_full"] = True
    if flow.metadata.get("shared_asset"):
        summary["shared_asset"] = True
    if flow.response is not None:
        summary["vary"] = sorted(field.lower().strip() for field in flow.response.headers.get("Vary", "").split(",") if field.strip())
        summary["public"] = bool(re.search(r"(?:^|,)\s*public(?:\s*,|\s*$)", flow.response.headers.get("Cache-Control", ""), re.I))
    if outcome in {"upstream_error", "replay_error"} and flow.error is not None:
        # Only label known messages. Other protocol errors can contain raw
        # request/response data and must not reach the structured log.
        message = flow.error.msg
        summary["transport_error"] = {
            "Client disconnected.": "client_disconnected",
            "server closed connection": "server_disconnected",
        }.get(message, "other")
        if message.startswith("HTTP/1 protocol error: peer closed connection without sending complete message body"):
            summary["transport_error"] = "incomplete_http1_body"
        if flow.response is not None:
            length = flow.response.headers.get("Content-Length", "")
            if re.fullmatch(r"[0-9]{1,16}", length):
                summary["expected_body_bytes"] = int(length)
            if writer := flow.metadata.get("writer"):
                # Count what the existing disk stream received without
                # buffering a body, scanning its file, or changing retries.
                try:
                    summary["spooled_body_bytes"] = writer[1].tell()
                except (OSError, ValueError):
                    pass
    LOG.info("proxy_cache %s", json.dumps(summary, separators=(",", ":")))


class ReplayCache:
    def running(self) -> None:
        self.replay_port = int(os.environ.get("PROXY_REPLAY_PORT", "0"))
        self.root = Path(os.environ["PROXY_CACHE_DIR"])
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.objects = self.root / "objects"
        self.objects.mkdir(mode=0o700, exist_ok=True)
        self.db = sqlite3.connect(self.root / "index.sqlite3", isolation_level=None)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.execute("""
            CREATE TABLE IF NOT EXISTS entries (
                key TEXT PRIMARY KEY, name TEXT NOT NULL, size INTEGER NOT NULL,
                expires INTEGER NOT NULL, used INTEGER NOT NULL, response TEXT NOT NULL
            )
        """)
        self.db.execute("CREATE INDEX IF NOT EXISTS entries_used ON entries (used)")
        self.db.execute("""
            CREATE TABLE IF NOT EXISTS public_assets (
                key TEXT PRIMARY KEY REFERENCES entries(key) ON DELETE CASCADE,
                cookie_free_key TEXT NOT NULL
            )
        """)
        self.db.execute("CREATE INDEX IF NOT EXISTS public_assets_cookie_free ON public_assets (cookie_free_key)")
        self.pending = {}
        self.relays = {}
        self.latest_cleanup = 0
        self.total = self.db.execute("SELECT COALESCE(SUM(size), 0) FROM entries").fetchone()[0]
        valid = {name for (name,) in self.db.execute("SELECT name FROM entries")}
        cutoff = time.time() - 600
        for path in self.objects.iterdir():
            # mitmproxy can reload the addon while the previous instance is writing.
            if path.name not in valid:
                try:
                    if path.stat().st_mtime < cutoff:
                        path.unlink(missing_ok=True)
                except FileNotFoundError:
                    pass
        self.evict(int(time.time()), 0)
        # mitmproxy reloads running() synchronously. Bind the address now and
        # await listener startup in request() before a cache hit uses it.
        relay_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        relay_socket.bind(("127.0.0.1", 0))
        self.relay_address = relay_socket.getsockname()
        self.relay = asyncio.get_running_loop().create_task(asyncio.start_server(self.serve_relay, sock=relay_socket))

    async def serve_relay(self, reader, writer):
        try:
            # These are single-use internal requests created by lookup(). Keep
            # the bounded send queue, but avoid a blocking thread per download
            # contending with mitmproxy's event loop for the Python GIL.
            writer.get_extra_info("socket").setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, RELAY_SEND_BUFFER)
            head = await reader.readuntil(b"\r\n\r\n")
            method, path, _ = head.split(b"\r\n", 1)[0].split(b" ", 2)
            entry = self.relays.pop(path.decode("ascii"), None) if method == b"GET" else None
            if entry is None:
                response = http.Response.make(404, b"")
                response.headers["Connection"] = "close"
                writer.write(assemble_response_head(response))
                await writer.drain()
                return
            body, status, reason, fields, size = entry
            with body:
                response = http.Response.make(status)
                response.reason = reason
                response.headers = http.Headers([(k.encode("latin-1"), v.encode("latin-1")) for k, v in fields])
                response.headers["Content-Length"] = str(size)
                writer.write(assemble_response_head(response))
                await writer.drain()
                # Native sendfile keeps large responses out of Python memory;
                # awaiting socket readiness preserves backpressure and lets
                # other clients make progress on this same event loop.
                await asyncio.get_running_loop().sendfile(writer.transport, body, offset=body.tell(), count=size)
        except (ConnectionError, asyncio.IncompleteReadError):
            pass
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except ConnectionError:
                pass

    def discard(self, key, name, size):
        self.db.execute("DELETE FROM entries WHERE key=?", (key,))
        (self.objects / name).unlink(missing_ok=True)
        self.total -= size

    def evict(self, now, incoming):
        if now - self.latest_cleanup >= 60:
            for row in self.db.execute("SELECT key, name, size FROM entries WHERE expires<=?", (now,)).fetchall():
                self.discard(*row)
            self.latest_cleanup = now
        while self.total + incoming > CACHE_SIZE:
            row = self.db.execute("SELECT key, name, size FROM entries ORDER BY used LIMIT 1").fetchone()
            if row is None:
                break
            self.discard(*row)

    def lookup(self, flow, key, byte_range=None, *, shared=False):
        now = int(time.time())
        row = self.db.execute("""
            SELECT name, size, expires, used, response, cookie_free_key
            FROM entries LEFT JOIN public_assets USING (key) WHERE key=?
        """, (key,)).fetchone()
        if row is None:
            return False
        name, object_size, expires, used, metadata, stored_public_key = row
        if expires <= now:
            self.discard(key, name, object_size)
            return False
        status, reason, fields, trailers = json.loads(metadata)
        if replay_expiry(flow.request.method, status, dict(fields), expires) <= now:
            self.discard(key, name, object_size)
            return False
        if shared:
            # A public response's body can be shared. Its cookies belong to the
            # client that received the original response.
            fields = [(name, value) for name, value in fields if name != "set-cookie"]
        prefix = flow.metadata.get("public_asset_prefix")
        if status in (200, 404) and not trailers and prefix and key == flow.metadata.get("cache_key") and not (stored_public_key or "").startswith(prefix):
            # Upgrade existing exact matches without fetching their bodies again.
            cached = http.Response.make(status)
            cached.headers = http.Headers([(k.encode("latin-1"), v.encode("latin-1")) for k, v in fields])
            public_key = self.public_asset_key(flow, cached)
            if public_key:
                self.db.execute("""
                    INSERT INTO public_assets VALUES (?, ?)
                    ON CONFLICT(key) DO UPDATE SET cookie_free_key=excluded.cookie_free_key
                """, (key, public_key))
        offset, size = 0, object_size
        if byte_range:
            # ZIP and WACZ readers fetch many small slices. A fresh complete
            # representation can answer single ranges without another origin request.
            headers = dict(fields)
            vary = {item.strip().lower() for name, value in fields if name == "vary" for item in value.split(",")}
            if (
                status != 200 or trailers or "content-range" in headers
                or headers.get("content-encoding", "identity").lower() != "identity"
                or headers.get("accept-ranges", "").lower() == "none" or vary & {"range", "*"}
            ):
                return False
            bounds = range_bounds(byte_range, size)
            if bounds is None:
                return False
            offset, end = bounds
            status, reason = 206, "Partial Content"
            fields = [(name, value) for name, value in fields
                      if name not in ("content-length", "content-md5", "content-digest")]
            fields.append(("content-range", f"bytes {offset}-{end}/{object_size}"))
            size = end - offset + 1
            fields.append(("content-length", str(size)))
        try:
            body = (self.objects / name).open("rb")
        except FileNotFoundError:
            self.discard(key, name, object_size)
            return False
        body.seek(offset)
        if size <= INLINE_RESPONSE_LIMIT or trailers or size <= export_status_limit(flow):
            with body:
                content = body.read(size)
            loaded = http.Response.make(status, content)
            loaded.reason = reason
            loaded.headers = http.Headers([(k.encode("latin-1"), v.encode("latin-1")) for k, v in fields])
            if trailers:
                loaded.trailers = http.Headers([(k.encode("latin-1"), v.encode("latin-1")) for k, v in trailers])
            elif flow.request.method != "HEAD" and status >= 200 and status not in (204, 205, 304):
                # Stored headers omit hop-by-hop framing, and HTTP/2 origins
                # can omit Content-Length. Frame the raw bytes for HTTP/1.1.
                loaded.headers["Content-Length"] = str(len(content))
            if pending_export_response(flow, loaded):
                self.discard(key, name, object_size)
                return False
            flow.response = loaded
        else:
            # Synthetic mitmproxy responses require a bytes object. Serve large
            # cached bodies over a private loopback connection to stream them.
            endpoint = "/" + uuid.uuid4().hex
            self.relays[endpoint] = (body, status, reason, fields, size)
            flow.metadata["relay"] = endpoint
            flow.request = http.Request.make("GET", f"http://127.0.0.1:{self.relay_address[1]}{endpoint}")
        if now - used >= 60:
            self.db.execute("UPDATE entries SET used=? WHERE key=?", (now, key))
        flow.metadata["hit"] = True
        if byte_range:
            flow.metadata["range_from_full"] = True
        return True

    def public_asset_key(self, flow, response):
        prefix = flow.metadata.get("public_asset_prefix")
        vary = shared_asset_vary(response) if prefix else None
        if vary is not None:
            return prefix + json.dumps([vary, public_asset_variant(flow.request, vary)], separators=(",", ":"))
        return None

    def lookup_public_asset(self, flow, prefix, byte_range):
        rows = self.db.execute("""
            SELECT entries.key, cookie_free_key FROM public_assets JOIN entries USING (key)
            WHERE cookie_free_key>=? AND cookie_free_key<? AND expires>?
            ORDER BY used DESC
        """, (prefix, prefix + "\uffff", int(time.time()))).fetchall()
        for key, cookie_free_key in rows:
            vary, variant = json.loads(cookie_free_key[len(prefix):])
            if public_asset_variant(flow.request, vary) == variant and self.lookup(flow, key, byte_range, shared=True):
                flow.metadata["shared_asset"] = True
                return True
        # Keep older public entries available until exact hits upgrade them.
        legacy = "shared:" + fingerprint(flow.request, SHARED_CACHE_IGNORED | ({b"range"} if byte_range else set()))
        rows = self.db.execute("""
            SELECT entries.key FROM public_assets JOIN entries USING (key)
            WHERE cookie_free_key=? AND expires>? ORDER BY used DESC
        """, (legacy, int(time.time()))).fetchall()
        for (key,) in rows:
            if self.lookup(flow, key, byte_range, shared=True):
                flow.metadata["shared_asset"] = True
                return True
        return False

    def replay_only(self, client) -> bool:
        return client.sockname[1] == self.replay_port

    def refuse_replay_miss(self, flow) -> None:
        flow.metadata["replay_miss"] = True
        flow.response = http.Response.make(502, b"No recorded response for this request.\n", {"x-ci-cache": "REPLAY-MISS"})

    def server_connect(self, data) -> None:
        # Guard the socket as well as the HTTP request, including raw CONNECT traffic.
        if self.replay_only(data.client) and data.server.address != self.relay_address:
            data.server.error = "Upstream connections are disabled on the replay-only port."

    def http_connect(self, flow: http.HTTPFlow) -> None:
        if not allowed(flow):
            flow.response = http.Response.make(403, b"Public web destinations only.\n")
            result(flow, "blocked")

    def requestheaders(self, flow: http.HTTPFlow) -> None:
        if not allowed(flow):
            flow.response = http.Response.make(403, b"Public web destinations only.\n")
        else:
            try:
                size = int(flow.request.headers.get("Content-Length", "0"))
            except ValueError:
                size = 0
            if size > MAX_BUFFERED_REQUEST:
                # The request hook needs a bounded body to match a POST in full.
                flow.request.stream = True

    async def request(self, flow: http.HTTPFlow) -> None:
        flow.metadata["destination"] = (flow.request.host, flow.request.method)
        if flow.response is not None:
            flow.metadata["blocked"] = True
            return
        if flow.request.raw_content is None or flow.request.headers.get("Upgrade"):
            if self.replay_only(flow.client_conn):
                self.refuse_replay_miss(flow)
            return
        path = flow.request.path.split("?", 1)[0]
        # APT's signed release manifest and mutable indexes must describe the
        # same repository generation. Independent replay lifetimes can mix old
        # manifests with new Packages files and fail signature/hash validation.
        # Hash-addressed indexes and package archives remain safe to replay.
        # PyPI indexes are also never replayed. Bypass before joining pending
        # requests so concurrent installers do not wait for an origin response
        # that cannot satisfy them, then all start another upstream handshake.
        if ("/dists/" in path and "/by-hash/" not in path) or (
            flow.request.host.lower() == "pypi.org" and path.startswith("/simple/")
        ):
            if self.replay_only(flow.client_conn):
                self.refuse_replay_miss(flow)
            return
        await self.relay
        key = fingerprint(flow.request)
        flow.metadata["cache_key"] = key
        flow.metadata["observation"] = {"key": key[:16], **observe(flow.request)}
        if (
            flow.request.method == "POST" and ICLOUD_EXPORT_HOST.fullmatch(flow.request.host)
            and flow.request.path.split("?", 1)[0].endswith("/check_shared_export_status")
        ):
            flow.metadata["icloud_export_poll"] = True
        if (
            flow.request.method == "GET" and flow.request.host.lower() == "takeout-pa.clients6.google.com"
            and DRIVE_EXPORT_STATUS_PATH.fullmatch(flow.request.path.split("?", 1)[0])
        ):
            flow.metadata["drive_export_poll"] = True
        byte_range = SINGLE_RANGE.fullmatch(flow.request.headers.get("Range", "").strip())
        complete = (
            fingerprint(flow.request, REQUEST_CACHE_IGNORED | {b"range"})
            if byte_range and flow.request.method == "GET"
            and not any(name.lower().startswith("if-") for name in flow.request.headers)
            else None
        )
        headers = flow.request.headers
        if flow.request.method == "GET" and "Authorization" not in headers and not any(name.lower().startswith("if-") for name in headers):
            if "Range" not in headers or byte_range:
                flow.metadata["public_asset_prefix"] = public_asset_prefix(flow.request)
        try:
            while not self.lookup(flow, key):
                if complete and self.lookup(flow, complete, byte_range):
                    return
                prefix = flow.metadata.get("public_asset_prefix")
                if prefix and self.lookup_public_asset(flow, prefix, byte_range):
                    return
                if self.replay_only(flow.client_conn):
                    self.refuse_replay_miss(flow)
                    return
                other = self.pending.get(key)
                if other is None:
                    future = asyncio.get_running_loop().create_future()
                    self.pending[key] = future
                    flow.metadata["leader"] = True
                    return
                if not await asyncio.wait_for(asyncio.shield(other), timeout=120):
                    # Mutable indexes and other uncacheable responses cannot
                    # satisfy followers. Let them reach the origin together
                    # instead of taking turns behind a new leader each time.
                    return
        except (OSError, ValueError, sqlite3.Error, TimeoutError):
            LOG.warning("Cache lookup unavailable")
            flow.metadata.pop("cache_key", None)
            if self.replay_only(flow.client_conn):
                self.refuse_replay_miss(flow)

    def responseheaders(self, flow: http.HTTPFlow) -> None:
        response = flow.response
        if flow.metadata.get("relay"):
            response.stream = True
            response.headers["x-ci-cache"] = "HIT"
            return
        if response.status_code == 101 or flow.request.method == "HEAD":
            return
        size = response.headers.get("Content-Length")
        if size and size.isdecimal() and int(size) <= INLINE_RESPONSE_LIMIT:
            return
        if not flow.metadata.get("leader"):
            response.stream = True
            return
        if size and size.isdecimal() and int(size) > MAX_OBJECT:
            response.stream = True
            return
        try:
            path = self.objects / (".tmp-" + uuid.uuid4().hex)
            stream = path.open("xb")
        except OSError:
            response.stream = True
            return
        flow.metadata["writer"] = (path, stream)

        def write_chunk(chunk):
            if stream.closed:
                return chunk
            try:
                if stream.tell() + len(chunk) > MAX_OBJECT:
                    stream.close()
                    path.unlink(missing_ok=True)
                else:
                    stream.write(chunk)
            except OSError:
                stream.close()
                path.unlink(missing_ok=True)
            return chunk

        response.stream = write_chunk
        response.headers["x-ci-cache"] = "MISS"

    def store(self, flow):
        response = flow.response
        writer = flow.metadata.get("writer")
        now = int(time.time())
        expires = replay_expiry(
            flow.request.method, response.status_code, response.headers, now + freshness(response)
        )
        if response.status_code < 200 or expires <= now:
            return False
        if writer:
            path, stream = writer
            if stream.closed:
                return False
            size = stream.tell()
            stream.close()
        elif response.raw_content is not None:
            size = len(response.raw_content)
            if size > MAX_OBJECT:
                return False
            path = self.objects / (".tmp-" + uuid.uuid4().hex)
            flow.metadata["buffered_path"] = path
            path.write_bytes(response.raw_content)
        else:
            return False
        if size <= export_status_limit(flow):
            # This response promises a later state for the same request. Keeping
            # it would prevent the exporter from ever seeing the download URL.
            if writer:
                poll = http.Response.make(response.status_code, path.read_bytes())
                poll.headers = response.headers
            else:
                poll = response
            if pending_export_response(flow, poll):
                return False
        key = flow.metadata["cache_key"]
        previous = self.db.execute("SELECT key, name, size FROM entries WHERE key=?", (key,)).fetchone()
        if previous is not None:
            self.discard(*previous)
        self.evict(now, size)
        if self.total + size > CACHE_SIZE:
            return False

        def encode(fields):
            return [(name.decode("latin-1"), value.decode("latin-1")) for name, value in fields]

        fields = encode(header_fields(response.headers, {b"x-ci-cache"}))
        trailers = encode(header_fields(response.trailers)) if response.trailers else []
        if size > BUFFER_SIZE and trailers:
            return False
        metadata = json.dumps((response.status_code, response.reason, fields, trailers))
        public_key = self.public_asset_key(flow, response) if not trailers else None
        name = uuid.uuid4().hex
        object_path = self.objects / name
        path.rename(object_path)
        try:
            if public_key:
                self.db.execute("BEGIN")
            self.db.execute("INSERT INTO entries VALUES (?,?,?,?,?,?)", (key, name, size, expires, now, metadata))
            if public_key:
                self.db.execute("INSERT INTO public_assets VALUES (?,?)", (key, public_key))
                self.db.execute("COMMIT")
        except sqlite3.Error:
            if self.db.in_transaction:
                self.db.execute("ROLLBACK")
            object_path.unlink(missing_ok=True)
            raise
        self.total += size
        return True

    def finish(self, flow, stored=False):
        writer = flow.metadata.pop("writer", None)
        if writer:
            path, stream = writer
            stream.close()
            path.unlink(missing_ok=True)
        path = flow.metadata.pop("buffered_path", None)
        if path:
            path.unlink(missing_ok=True)
        relay = self.relays.pop(flow.metadata.get("relay"), None)
        if relay:
            relay[0].close()
        if flow.metadata.pop("leader", False):
            future = self.pending.pop(flow.metadata["cache_key"], None)
            if future and not future.done():
                future.set_result(stored)

    def response(self, flow: http.HTTPFlow) -> None:
        stored = False
        try:
            if flow.metadata.get("blocked"):
                result(flow, "blocked")
            elif flow.metadata.get("replay_miss"):
                result(flow, "replay_miss")
            elif flow.metadata.get("hit"):
                flow.response.headers["x-ci-cache"] = "HIT"
                result(flow, "hit")
            else:
                stored = flow.metadata.get("leader") and self.store(flow)
                flow.response.headers["x-ci-cache"] = "MISS" if stored else "BYPASS"
                result(flow, "miss" if stored else "bypass")
        except (OSError, ValueError, sqlite3.Error):
            result(flow, "store_error")
        finally:
            self.finish(flow, stored)

    def error(self, flow: http.HTTPFlow) -> None:
        result(flow, "replay_error" if flow.metadata.get("hit") else "upstream_error")
        self.finish(flow)


addons = [ReplayCache()]
