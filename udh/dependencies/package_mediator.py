"""Mediação somente leitura de pacotes entre o Core e o resolvedor via UDS."""
from collections import OrderedDict, deque
from contextlib import contextmanager, suppress
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import errno
import hashlib
from html.parser import HTMLParser
import hmac
from http import HTTPStatus
import io
import ipaddress
from itertools import islice
import json
import os
from pathlib import Path
import re
import secrets
import select
import socket
import ssl
import struct
from tempfile import TemporaryDirectory, TemporaryFile
import threading
import time
from types import MappingProxyType
from urllib.parse import urljoin, urlsplit

from .dependency_policy import (
    StackDependencyProfile,
    ValidatedManifest,
    _parse_wheel_tags,
    normalize_package_name,
    parse_strict_version,
    parse_untrusted_manifest,
)
from ..core.domain import CoreError, require_canonical_uuid
from ..core.trust_store import TrustStoreError


_MIB = 2**20
_CATALOG_HOST = 'pypi.org'
_WHEEL_HOST = 'files.pythonhosted.org'
_LIMITS = MappingProxyType({
    'header_bytes': 8192, 'request_line_bytes': 2048, 'read_seconds': 2,
    'backlog': 8, 'connections': 2, 'preauth_rate': 64, 'preauth_total': 320,
    'preauth_failures': 64, 'rate_window_seconds': 60, 'rate': 30,
    'requests': 256, 'not_found': 8, 'catalog_bytes': _MIB,
    'catalog_total': 16 * _MIB, 'catalog_links': 512, 'wheel_bytes': 32 * _MIB,
    'wheel_total': 128 * _MIB, 'session_seconds': 300, 'request_seconds': 30,
    'redirects': 2, 'resolver_slots': 4, 'sessions': 4, 'cache_seconds': 60,
    'cache_entries': 128, 'cache_bytes': 144 * _MIB, 'names': 128,
    'inspections': 128, 'arcs': 512, 'inspection_bytes': 256 * _MIB,
    'run_sessions': 2, 'retry_wait_seconds': 60,
})
_NAME = r'[a-z0-9]+(?:-[a-z0-9]+)*'
_HASH = r'[0-9a-f]{64}'
_FILENAME = r'(?=[^/]{1,200}\Z)[A-Za-z0-9][A-Za-z0-9._+-]*\.whl'
_CATALOG_ROUTE = re.compile(rf'/v1/simple/({_NAME})/')
_WHEEL_ROUTE = re.compile(rf'/v1/wheels/({_HASH})/({_FILENAME})')
_HEADER_NAME = re.compile(rb'[!#$%&\'*+\-.^_`|~0-9A-Za-z]+')
_EMPTY_SHA = hashlib.sha256(b'').hexdigest()
_RESOLVERS = threading.BoundedSemaphore(_LIMITS['resolver_slots'])
_SESSIONS_LOCK = threading.Lock()
_ACTIVE_RUNS = set()
_NON_UNICAST_V4 = tuple(map(ipaddress.ip_network, ('192.0.0.0/24', '192.88.99.0/24')))
_NON_UNICAST_V6 = tuple(map(ipaddress.ip_network, ('2001::/23', '2001:db8::/32', '3fff::/20')))
_GLOBAL_V6 = ipaddress.ip_network('2000::/3')


def _json_bytes(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


class PackageMediatorError(CoreError):
    """Falha do protocolo ou da política, sem propagar entrada não confiável."""

    def __init__(self, status: int, reason: str):
        super().__init__(reason)
        self.status = status
        self.reason = reason


@dataclass(frozen=True)
class PackageRoutePolicy:
    profile: StackDependencyProfile

    def __post_init__(self):
        if (type(self.profile) is not StackDependencyProfile
                or not self.profile.allow_external_packages
                or 'wheel' not in self.profile.allowed_artifact_kinds
                or _CATALOG_HOST not in self.profile.allowed_registries):
            raise PackageMediatorError(403, 'PACKAGE_PROFILE_NOT_ALLOWED')

    def to_dict(self):
        return {
            'schema_version': 1, 'purpose': 'pacotes', 'direction': 'read',
            'credential_domain': 'none', 'response_trust': 'untrusted',
            'stack_profile': self.profile.stack_profile,
            'profile_policy_sha256': self.profile.policy_sha256,
            'registries': sorted(set(self.profile.allowed_registries) & {_CATALOG_HOST, _WHEEL_HOST}),
            'routes': {_CATALOG_HOST: '/simple/<name>/', _WHEEL_HOST: '/packages/<path>/<filename>'},
            'scheme': 'https', 'port': 443, 'methods': ['GET', 'HEAD'],
            'wheel_bytes': min(self.profile.max_package_bytes, _LIMITS['wheel_bytes']),
            'limits': dict(_LIMITS), 'cache_rule': 'session-success-lru',
        }

    @property
    def route_policy_sha256(self):
        return hashlib.sha256(_json_bytes(self.to_dict())).hexdigest()


@dataclass(frozen=True)
class WheelLink:
    name: str
    filename: str
    registry: str
    sha256: str
    url: str


@dataclass(frozen=True)
class DeliveryReceipt:
    run_id: str
    attempt_id: str
    manifest_sha256: str
    policy_sha256: str
    route_policy_sha256: str
    name: str
    filename: str
    registry: str
    sha256: str
    size_bytes: int
    audit_sequence: int


@dataclass
class _Access:
    method: str = 'INVALID'
    initial_origin: str | None = None
    final_origin: str | None = None
    origin_status: int | None = None
    upstream_bytes: int = 0
    redirects: int = 0
    cache_status: str = 'none'


@dataclass
class _Body:
    stream: object
    size: int
    sha256: str
    expires: float


def _origin_url(url, catalog_name, filename=None):
    """Valida o destino antes de qualquer resolução ou conexão."""
    if (not url.isascii() or any(ord(char) <= 32 or ord(char) >= 127 for char in url)
            or any(char in url for char in '\\%?#') or len(url) > 2048):
        raise PackageMediatorError(403, 'PACKAGE_ORIGIN_NOT_ALLOWED')
    try:
        parsed = urlsplit(url)
    except ValueError:
        raise PackageMediatorError(403, 'PACKAGE_ORIGIN_NOT_ALLOWED') from None
    host = _CATALOG_HOST if filename is None else _WHEEL_HOST
    path = parsed.path
    if parsed.scheme != 'https' or parsed.netloc not in (host, host + ':443'):
        raise PackageMediatorError(403, 'PACKAGE_ORIGIN_NOT_ALLOWED')
    if filename is None:
        allowed = path == f'/simple/{catalog_name}/'
    else:
        parts = path.split('/')
        allowed = (
            4 <= len(parts) <= 12 and parts[:2] == ['', 'packages'] and parts[-1] == filename
            and all(re.fullmatch(r'[A-Za-z0-9._+-]+', part) and part not in ('.', '..')
                    for part in parts[2:])
        )
    if not allowed:
        raise PackageMediatorError(403, 'PACKAGE_ORIGIN_NOT_ALLOWED')
    return host, path


def _remaining(deadline, clock):
    remaining = deadline - clock()
    if remaining <= 0:
        raise PackageMediatorError(504, 'PACKAGE_REQUEST_TIMEOUT')
    return remaining


def _global_ip(raw):
    addr = ipaddress.ip_address(raw)
    if (not addr.is_global or addr.is_multicast or addr.is_reserved or addr.is_link_local
            or (addr.version == 4 and any(addr in net for net in _NON_UNICAST_V4))
            or (addr.version == 6 and (addr.scope_id or addr.ipv4_mapped or addr.sixtofour or addr.teredo
                                       or addr not in _GLOBAL_V6
                                       or any(addr in net for net in _NON_UNICAST_V6)))):
        raise PackageMediatorError(403, 'PACKAGE_ADDRESS_NOT_ALLOWED')
    return addr


class _DeadlineRead(io.RawIOBase):
    def __init__(self, tls, deadline, clock, control):
        self.tls = tls
        self.deadline = deadline
        self.clock = clock
        self.control = control

    def readable(self):
        return True

    def readinto(self, target):
        self.control.check()
        self.tls.settimeout(_remaining(self.deadline, self.clock))
        return self.tls.recv_into(target)


class _OriginControl:
    """Serializa a admissão de novos efeitos de rede com a finalização e revogação."""

    def __init__(self, condition, admits):
        self.condition = condition
        self.admits = admits
        self.socket = None
        self.cancelled = False

    def check(self, *, new_effect=False):
        with self.condition:
            if self.cancelled or (new_effect and not self.admits()):
                raise PackageMediatorError(403, 'PACKAGE_SESSION_CLOSED')

    def cancel(self):
        with self.condition:
            self.cancelled = True
            if self.socket is not None:
                with suppress(OSError):
                    self.socket.shutdown(socket.SHUT_RDWR)
                self.socket.close()
            self.condition.notify_all()


def _wire_line(reader, maximum):
    line = reader.readline(maximum + 1)
    if len(line) > maximum or not line.endswith(b'\r\n'):
        raise PackageMediatorError(502, 'PACKAGE_ORIGIN_FRAMING')
    return line[:-2]


def _wire_headers(reader, *, budget):
    headers = []
    while True:
        line = _wire_line(reader, min(8192, budget))
        budget -= len(line) + 2
        if not line:
            return headers
        name, separator, value = line.partition(b':')
        if (not separator or not _HEADER_NAME.fullmatch(name)
                or any(char != 9 and not 32 <= char <= 126 for char in value)):
            raise PackageMediatorError(502, 'PACKAGE_ORIGIN_FRAMING')
        headers.append((name.decode('ascii').lower(), value.strip(b' \t').decode('ascii')))


class _ChunkedBody:
    """Decodifica apenas chunks integralmente enquadrados, com trailers limitados."""

    def __init__(self, reader):
        self.reader = reader
        self.remaining = 0
        self.need_delimiter = False
        self.ended = False

    def read(self, size):
        if self.ended:
            return b''
        if not self.remaining:
            if self.need_delimiter and self.reader.read(2) != b'\r\n':
                raise PackageMediatorError(502, 'PACKAGE_ORIGIN_FRAMING')
            line = _wire_line(self.reader, 1024)
            chunk = re.fullmatch(
                rb'([0-9A-Fa-f]{1,16})(?:;[!#$%&\'*+\-.^_`|~0-9A-Za-z]+'
                rb'(?:=(?:[!#$%&\'*+\-.^_`|~0-9A-Za-z]+|"(?:[\x20\x21\x23-\x5b\x5d-\x7e]|\\[\x20-\x7e])*"))?)*',
                line,
            )
            if chunk is None:
                raise PackageMediatorError(502, 'PACKAGE_ORIGIN_FRAMING')
            self.remaining = int(chunk[1], 16)
            if not self.remaining:
                trailers = _wire_headers(self.reader, budget=8192)
                if any(name in {'content-length', 'transfer-encoding', 'content-encoding', 'location'}
                       for name, _ in trailers):
                    raise PackageMediatorError(502, 'PACKAGE_ORIGIN_FRAMING')
                self.ended = True
                return b''
        data = self.reader.read1(min(size, self.remaining))
        if not data:
            raise PackageMediatorError(502, 'PACKAGE_ORIGIN_FRAMING')
        self.remaining -= len(data)
        self.need_delimiter = not self.remaining
        return data


class _HTTPSOrigin:
    def __init__(self, clock, *, lookup=socket.getaddrinfo):
        self.clock = clock
        self.lookup = lookup

    def _resolve(self, host, deadline, control):
        result = []

        def resolve():
            try:
                control.check(new_effect=True)
                addresses = self.lookup(host, 443, socket.AF_UNSPEC, socket.SOCK_STREAM, socket.IPPROTO_TCP)
            except Exception:
                addresses = ()
            finally:
                _RESOLVERS.release()
            with control.condition:
                result.append(addresses)
                control.condition.notify_all()

        with control.condition:
            control.check(new_effect=True)
            if not _RESOLVERS.acquire(blocking=False):
                raise PackageMediatorError(503, 'PACKAGE_RESOLVER_BUSY')
            try:
                threading.Thread(target=resolve, daemon=True).start()
            except BaseException:
                _RESOLVERS.release()
                raise
            while not result:
                control.check(new_effect=True)
                control.condition.wait(_remaining(deadline, self.clock))
            control.check(new_effect=True)
            addresses = result[0]
        if not addresses:
            raise PackageMediatorError(502, 'PACKAGE_DNS_UNAVAILABLE')
        validated = []
        for family, kind, proto, _, endpoint in addresses:
            try:
                addr = _global_ip(endpoint[0])
                expected_family = socket.AF_INET if addr.version == 4 else socket.AF_INET6
                if (family != expected_family or kind != socket.SOCK_STREAM or proto != socket.IPPROTO_TCP
                        or endpoint[1] != 443 or (family == socket.AF_INET6 and endpoint[2:] != (0, 0))):
                    raise ValueError
            except (ValueError, IndexError):
                raise PackageMediatorError(403, 'PACKAGE_ADDRESS_NOT_ALLOWED') from None
            numeric = (str(addr), 443) if family == socket.AF_INET else (str(addr), 443, 0, 0)
            validated.append((family, addr, numeric))
        return validated[0]

    @contextmanager
    def fetch(self, url, deadline, *, control=None):
        parsed = urlsplit(url)
        host = parsed.hostname
        if host not in (_CATALOG_HOST, _WHEEL_HOST):
            raise PackageMediatorError(403, 'PACKAGE_ORIGIN_NOT_ALLOWED')
        control = control or _OriginControl(threading.Condition(), lambda: True)
        family, address, endpoint = self._resolve(host, deadline, control)
        raw = None
        tls = None
        try:
            context = ssl.create_default_context()
            if not context.check_hostname or context.verify_mode != ssl.CERT_REQUIRED:
                raise PackageMediatorError(502, 'PACKAGE_TLS_REQUIRED')
            with control.condition:
                control.check(new_effect=True)
                _remaining(deadline, self.clock)
                raw = socket.socket(family, socket.SOCK_STREAM, socket.IPPROTO_TCP)
                control.socket = raw
                raw.setblocking(False)
                connect_status = raw.connect_ex(endpoint)
            if connect_status in (errno.EINPROGRESS, errno.EWOULDBLOCK, errno.EALREADY, errno.EINTR):
                while not select.select([], [raw], [], min(0.2, _remaining(deadline, self.clock)))[1]:
                    control.check()
                connect_status = raw.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
            if connect_status:
                raise OSError(connect_status, 'Conexão HTTPS não estabelecida.')
            if self._peer(raw) != (address, 443):
                raise PackageMediatorError(403, 'PACKAGE_PEER_MISMATCH')
            with control.condition:
                control.check(new_effect=True)
                raw.settimeout(_remaining(deadline, self.clock))
                tls = context.wrap_socket(
                    raw, server_hostname=host, do_handshake_on_connect=False, suppress_ragged_eofs=False,
                )
                control.socket = tls
            tls.do_handshake()
            if self._peer(tls) != (address, 443):
                raise PackageMediatorError(403, 'PACKAGE_PEER_MISMATCH')
            accept = 'application/vnd.pypi.simple.v1+html' if host == _CATALOG_HOST else 'application/octet-stream'
            request = (f'GET {parsed.path} HTTP/1.1\r\nHost: {host}\r\nAccept: {accept}\r\n'
                       'Accept-Encoding: identity\r\nConnection: close\r\n\r\n')
            control.check(new_effect=True)
            tls.settimeout(_remaining(deadline, self.clock))
            tls.sendall(request.encode('ascii'))
            with io.BufferedReader(_DeadlineRead(tls, deadline, self.clock, control)) as reader:
                status_line = _wire_line(reader, 2048)
                status_match = re.fullmatch(rb'HTTP/1\.[01] ([1-5][0-9]{2})(?: [\x20-\x7e]*)?', status_line)
                if status_match is None:
                    raise PackageMediatorError(502, 'PACKAGE_ORIGIN_FRAMING')
                headers = _wire_headers(reader, budget=64 * 1024)
                transfer = [value.lower() for name, value in headers if name == 'transfer-encoding']
                read = _ChunkedBody(reader).read if transfer == ['chunked'] else reader.read1
                yield int(status_match[1]), headers, read
        except TimeoutError:
            control.check()
            raise PackageMediatorError(504, 'PACKAGE_REQUEST_TIMEOUT') from None
        except PackageMediatorError:
            raise
        except (OSError, ValueError):
            control.check()
            raise PackageMediatorError(502, 'PACKAGE_ORIGIN_UNAVAILABLE') from None
        finally:
            with control.condition:
                if tls is not None:
                    tls.close()
                if raw is not None:
                    raw.close()
                control.socket = None

    @staticmethod
    def _peer(sock):
        peer = sock.getpeername()
        return ipaddress.ip_address(peer[0]), peer[1]


class _CatalogParser(HTMLParser):
    def __init__(self, name, registries):
        super().__init__(convert_charrefs=True)
        self.name = name
        self.registries = registries
        self.count = 0
        self.links = {}

    def handle_starttag(self, tag, attrs):
        if tag != 'a':
            return
        self.count += 1
        if self.count > _LIMITS['catalog_links']:
            raise PackageMediatorError(502, 'PACKAGE_CATALOG_LIMIT')
        targets = [value for key, value in attrs if key == 'href']
        if len(targets) != 1 or not targets[0]:
            return
        url, separator, fragment = targets[0].partition('#')
        if not separator or not re.fullmatch(rf'sha256=({_HASH})', fragment):
            return
        filename = url.rsplit('/', 1)[-1]
        if not re.fullmatch(_FILENAME, filename) or '..' in filename:
            return
        parts = filename[:-4].split('-')
        if len(parts) not in (5, 6) or not all(parts):
            return
        try:
            if normalize_package_name(parts[0]) != self.name:
                return
            version = parse_strict_version(parts[1]).raw
            python_tags, abi, platform = _parse_wheel_tags(
                filename, expected_name=self.name, expected_version=version,
            )
            if 'py3' not in python_tags.split('.') or abi != 'none' or platform != 'any':
                return
            host, path = _origin_url(url, self.name, filename)
        except CoreError:
            return
        if host not in self.registries:
            return
        link = WheelLink(self.name, filename, host, fragment[7:], f'https://{host}{path}')
        previous = self.links.get(filename)
        if previous is not None and previous != link:
            raise PackageMediatorError(502, 'PACKAGE_CATALOG_CONFLICT')
        self.links[filename] = link


def _read_request(conn, deadline, clock, access):
    buffer = bytearray()
    while b'\r\n\r\n' not in buffer:
        remaining = _LIMITS['header_bytes'] + 1 - len(buffer)
        if remaining <= 0:
            raise PackageMediatorError(400, 'PACKAGE_BAD_REQUEST')
        wait = deadline - clock()
        if wait <= 0:
            raise PackageMediatorError(504, 'PACKAGE_REQUEST_TIMEOUT')
        conn.settimeout(wait)
        chunk = conn.recv(min(4096, remaining))
        if not chunk:
            raise PackageMediatorError(400, 'PACKAGE_BAD_REQUEST')
        buffer.extend(chunk)
        if access.method == 'INVALID' and (end := buffer.find(b'\r\n', 0, _LIMITS['request_line_bytes'] + 2)) >= 0:
            if re.fullmatch(rb'HEAD [!-~]+ HTTP/1\.1', buffer[:end]):
                access.method = 'HEAD'
    head, _, extra = bytes(buffer).partition(b'\r\n\r\n')
    lines = head.split(b'\r\n')
    request = re.fullmatch(rb'([A-Z]+) ([!-~]+) HTTP/1\.1', lines[0])
    if request is None:
        raise PackageMediatorError(400, 'PACKAGE_BAD_REQUEST')
    method = request[1].decode()
    access.method = method if method in ('GET', 'HEAD') else 'INVALID'
    if len(head) + 4 > _LIMITS['header_bytes'] or len(lines[0]) > _LIMITS['request_line_bytes']:
        raise PackageMediatorError(400, 'PACKAGE_BAD_REQUEST')
    if not extra and select.select([conn], [], [], 0)[0]:
        with suppress(BlockingIOError):
            extra = conn.recv(1, socket.MSG_PEEK | socket.MSG_DONTWAIT)
    if extra:
        raise PackageMediatorError(400, 'PACKAGE_BAD_REQUEST')
    headers = {}
    restricted = {b'host', b'authorization', b'content-length', b'transfer-encoding', b'expect'}
    for line in lines[1:]:
        name, separator, value = line.partition(b':')
        if (not separator or not _HEADER_NAME.fullmatch(name)
                or any(char != 9 and not 32 <= char <= 126 for char in value)):
            raise PackageMediatorError(400, 'PACKAGE_BAD_REQUEST')
        name = name.lower()
        if name in restricted and name in headers:
            raise PackageMediatorError(400, 'PACKAGE_BAD_REQUEST')
        headers[name] = value.strip(b' \t')
    if (headers.get(b'host') != b'packages' or headers.get(b'content-length', b'0') != b'0'
            or b'transfer-encoding' in headers or b'expect' in headers):
        raise PackageMediatorError(400, 'PACKAGE_BAD_REQUEST')
    return method, request[2].decode(), headers.get(b'authorization', b'')


class PackageMediator:
    """Entrada interna do coordenador; o chamador decide a autorização do run."""

    def __init__(self, trust_store, *, origin=None, ipc_parent=None, clock=time.monotonic):
        self.trust_store = trust_store
        self.clock = clock
        self.ipc_parent = ipc_parent
        self.origin = origin if origin is not None else _HTTPSOrigin(clock)

    def open_session(self, *, run_id, attempt_id, policy, manifest, uid, gid, peer_check=None,
                     inspect_wheel=None):
        require_canonical_uuid(run_id, 'Run de pacotes')
        require_canonical_uuid(attempt_id, 'Tentativa de pacotes')
        if type(policy) is not PackageRoutePolicy or type(manifest) is not ValidatedManifest:
            raise PackageMediatorError(403, 'PACKAGE_CONTEXT_NOT_ALLOWED')
        canonical = parse_untrusted_manifest(manifest.to_payload_dict(), profile=policy.profile)
        if (canonical != manifest or not manifest.dependencies
                or len(manifest.dependencies) > _LIMITS['names']
                or type(uid) is not int or type(gid) is not int or min(uid, gid) < 0):
            raise PackageMediatorError(403, 'PACKAGE_CONTEXT_NOT_ALLOWED')
        with _SESSIONS_LOCK:
            if run_id in _ACTIVE_RUNS or len(_ACTIVE_RUNS) >= _LIMITS['sessions']:
                raise PackageMediatorError(429, 'PACKAGE_SESSION_LIMIT')
            _ACTIVE_RUNS.add(run_id)
        try:
            return _PackageSession(self, run_id, attempt_id, policy, manifest, uid, gid,
                                   peer_check, inspect_wheel)
        except BaseException:
            self._release(run_id)
            raise

    def _release(self, run_id):
        with _SESSIONS_LOCK:
            _ACTIVE_RUNS.remove(run_id)


class _PackageSession:
    def __init__(self, mediator, run_id, attempt_id, policy, manifest, uid, gid, peer_check,
                 inspect_wheel):
        self.mediator = mediator
        self.clock = mediator.clock
        self.run_id = run_id
        self.attempt_id = attempt_id
        self.policy = policy
        self.policy_sha = policy.profile.policy_sha256
        self.route_sha = policy.route_policy_sha256
        self.manifest = manifest
        self.uid = uid
        self.gid = gid
        self.peer_check = peer_check
        self.inspect_wheel = inspect_wheel
        self.token = secrets.token_hex(32)
        self._condition = threading.Condition()
        self._audit_lock = threading.Lock()
        self._connections = set()
        self._state = 'open'
        self._failure = None
        self._origin_control = _OriginControl(self._condition, lambda: self._state == 'open')
        self._active_deadline = None
        self._queued = False
        self._deadline = self.clock() + _LIMITS['session_seconds']
        self._preauth = deque()
        self._preauth_total = self._preauth_failures = 0
        self._saturation_audited = False
        self._rate = deque()
        self._requests = self._not_found = 0
        self._catalog_bytes = self._wheel_bytes = self._delivered_bytes = 0
        self._inspection_bytes = self._arcs = 0
        self._allowed_names = {dep.name: None for dep in manifest.dependencies}
        self._links = {}
        self._inspected = set()
        self._receipts = {}
        self._cache = OrderedDict()
        self._cache_bytes = 0
        self._cleaning = False
        self._cleaned = False
        self._released = False
        self._directory = TemporaryDirectory(prefix='udh-pkgs-', dir=mediator.ipc_parent)
        self.socket_path = Path(self._directory.name) / 'packages.sock'
        self._listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            self.socket_path.parent.chmod(0o700)
            self._listener.bind(str(self.socket_path))
            self.socket_path.chmod(0o600)
            self._listener.settimeout(0.2)
            self._listener.listen(_LIMITS['backlog'])
            self._acceptor = threading.Thread(target=self._accept, daemon=True)
            self._acceptor.start()
        except BaseException:
            self._listener.close()
            self._directory.cleanup()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *_):
        with self._condition:
            sealed = self._state == 'sealed'
        if not sealed:
            self.revoke()

    def _expired(self, deadline):
        if self.clock() >= deadline:
            raise PackageMediatorError(504, 'PACKAGE_REQUEST_TIMEOUT')

    def _evict_rate(self, timestamps, now):
        while timestamps and timestamps[0] <= now - _LIMITS['rate_window_seconds']:
            timestamps.popleft()

    def _accept(self):
        while True:
            with self._condition:
                if self._state != 'open':
                    return
                if self.clock() >= self._deadline:
                    break
            try:
                conn, _ = self._listener.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            with self._condition:
                now = self.clock()
                if now >= self._deadline:
                    conn.close()
                    break
                self._evict_rate(self._preauth, now)
                admitted = (self._state == 'open' and now < self._deadline
                            and len(self._connections) < _LIMITS['connections']
                            and len(self._preauth) < _LIMITS['preauth_rate']
                            and self._preauth_total < _LIMITS['preauth_total'])
                if admitted:
                    self._preauth.append(now)
                    self._preauth_total += 1
                    self._connections.add(conn)
                    threading.Thread(target=self._handle, args=(conn,), daemon=True).start()
                    continue
                audit = self._state == 'open' and not self._saturation_audited
                self._saturation_audited |= audit
            conn.close()
            if audit:
                try:
                    self._audit(_Access(), 429, 'PACKAGE_CONNECTION_LIMIT')
                except (OSError, TrustStoreError):
                    self.revoke()
        self._abort(failure=PackageMediatorError(504, 'PACKAGE_REQUEST_TIMEOUT'))
        self._cleanup()

    def _claim(self):
        with self._condition:
            while self._active_deadline is not None:
                if self._queued or self._state != 'open':
                    raise PackageMediatorError(429, 'PACKAGE_REQUEST_LIMIT')
                self._queued = True
                try:
                    deadline = self._active_deadline
                    while self._active_deadline is not None and self._state == 'open':
                        self._expired(deadline)
                        self._condition.wait(deadline - self.clock())
                finally:
                    self._queued = False
            if self._state != 'open':
                raise PackageMediatorError(403, 'PACKAGE_SESSION_CLOSED')
            now = self.clock()
            self._expired(self._deadline)
            self._evict_rate(self._rate, now)
            if (self._requests >= _LIMITS['requests'] or len(self._rate) >= _LIMITS['rate']
                    or self._not_found >= _LIMITS['not_found']):
                raise PackageMediatorError(429, 'PACKAGE_REQUEST_LIMIT')
            self._rate.append(now)
            self._requests += 1
            self._active_deadline = min(self._deadline, now + _LIMITS['request_seconds'])
            return self._active_deadline

    def _handle(self, conn):
        access = _Access()
        claimed = False
        audited = False
        sent = False
        inspecting = False
        failure = None
        authenticated = False
        deadline = min(self._deadline, self.clock() + _LIMITS['read_seconds'])
        try:
            method, target, authorization = _read_request(conn, deadline, self.clock, access)
            pid, uid, gid = struct.unpack('3i', conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
            if (pid <= 0 or (uid, gid) != (self.uid, self.gid)
                    or not hmac.compare_digest(authorization, b'Bearer ' + self.token.encode('ascii'))
                    or (self.peer_check is not None and not self.peer_check(pid))):
                raise PackageMediatorError(401, 'PACKAGE_AUTH_REQUIRED')
            authenticated = True
            if method not in ('GET', 'HEAD'):
                raise PackageMediatorError(405, 'PACKAGE_METHOD_NOT_ALLOWED')
            deadline = self._claim()
            claimed = True
            body, link = self._get(target, access, deadline)
            count = body.size if method == 'GET' else 0
            if link is not None and self._delivered_bytes + count > _LIMITS['wheel_total']:
                raise PackageMediatorError(429, 'PACKAGE_DELIVERY_LIMIT')
            audited = True
            sequence = self._audit(access, 200, 'PACKAGE_OK', count, body.sha256 if count else _EMPTY_SHA)
            sent = True
            self._send_headers(conn, 200, body.size, deadline, binary=link is not None)
            if method == 'GET':
                if link is not None:
                    self._delivered_bytes += count
                body.stream.seek(0)
                while chunk := body.stream.read(65536):
                    self._send(conn, chunk, deadline)
                if link is not None:
                    inspecting = True
                    self._complete_delivery(link, body, sequence, deadline)
        except PackageMediatorError as exc:
            failure = exc
        except TimeoutError:
            failure = PackageMediatorError(504, 'PACKAGE_REQUEST_TIMEOUT')
        except (OSError, TrustStoreError):
            failure = PackageMediatorError(503, 'PACKAGE_INFRA_ERROR')
            if audited and not sent:
                self._abort(keep=conn)
        except Exception:
            failure = PackageMediatorError(503, 'PACKAGE_INFRA_ERROR')
            self._abort(keep=conn, failure=failure)
        finally:
            if failure is not None and not sent:
                if failure.status == 504 and authenticated:
                    self._abort(keep=conn, failure=failure)
                self._deny(conn, access, failure, audited)
            elif failure is not None and sent:
                try:
                    self._audit(access, failure.status, failure.reason)
                except (OSError, TrustStoreError):
                    self._abort(failure=PackageMediatorError(503, 'PACKAGE_AUDIT_FAILED'))
                if inspecting or failure.status == 504:
                    self._abort(failure=failure)
            if failure is not None and not authenticated:
                with self._condition:
                    self._preauth_failures += 1
                    too_many = self._preauth_failures >= _LIMITS['preauth_failures']
                if too_many:
                    self._abort()
            with self._condition:
                conn.close()
                self._connections.discard(conn)
                if claimed:
                    self._active_deadline = None
                self._condition.notify_all()
            self._cleanup()

    def _deny(self, conn, access, failure, audited):
        status, reason = failure.status, failure.reason
        if not audited:
            try:
                self._audit(access, status, reason)
            except (OSError, TrustStoreError):
                status, reason = 503, 'PACKAGE_AUDIT_FAILED'
                self._abort(keep=conn)
        elif status == 503:
            reason = 'PACKAGE_AUDIT_FAILED'
        body = _json_bytes({'reason_code': reason})
        deadline = self.clock() + _LIMITS['read_seconds']
        with suppress(OSError, PackageMediatorError):
            self._send_headers(conn, status, len(body), deadline)
            if access.method != 'HEAD':
                self._send(conn, body, deadline)

    def _send_headers(self, conn, status, length, deadline, *, binary=False):
        content_type = 'application/octet-stream' if binary else 'application/json'
        headers = (f'HTTP/1.1 {status} {HTTPStatus(status).phrase}\r\nContent-Length: {length}\r\n'
                   f'Content-Type: {content_type}\r\nConnection: close\r\nX-UDH-Trust: untrusted\r\n\r\n')
        self._send(conn, headers.encode('ascii'), deadline)

    def _send(self, conn, data, deadline):
        self._expired(deadline)
        conn.settimeout(deadline - self.clock())
        conn.sendall(data)

    def _audit(self, access, status, reason, size=0, digest=None):
        with self._audit_lock:
            record = {
                **asdict(access), 'schema_version': 1,
                'timestamp': datetime.now(timezone.utc).isoformat(timespec='microseconds').replace('+00:00', 'Z'),
                'run_id': self.run_id, 'attempt_id': self.attempt_id,
                'purpose': 'pacotes', 'destination': access.initial_origin or 'local',
                'status_code': status, 'bytes': size, 'response_sha256': digest, 'policy_sha256': self.route_sha,
                'reason_code': reason, 'verdict': 'ALLOW' if status == 200 else 'DENY',
                'redirect_count': access.redirects,
            }
            del record['redirects']
            return self.mediator.trust_store.append_package_audit(self.run_id, record)

    def _get(self, target, access, deadline):
        match = _CATALOG_ROUTE.fullmatch(target)
        link = None
        if match:
            name = match[1]
            if name not in self._allowed_names:
                raise PackageMediatorError(403, 'PACKAGE_NAME_NOT_AUTHORIZED')
            url = f'https://{_CATALOG_HOST}/simple/{name}/'
            maximum = _LIMITS['catalog_bytes']
        else:
            match = _WHEEL_ROUTE.fullmatch(target)
            if not match:
                raise PackageMediatorError(400, 'PACKAGE_BAD_REQUEST')
            link = self._links.get(match[2])
            if link is None or link.sha256 != match[1]:
                raise PackageMediatorError(403, 'PACKAGE_WHEEL_NOT_AUTHORIZED')
            name, url = link.name, link.url
            maximum = self.policy.to_dict()['wheel_bytes']
        self._expire_cache()
        if target in self._cache:
            self._cache.move_to_end(target)
            access.cache_status = 'hit'
            access.initial_origin = _CATALOG_HOST if link is None else link.registry
            return self._cache[target], link
        access.cache_status = 'miss'
        body = self._download(url, name, link, maximum, access, deadline)
        self._cache[target] = body
        self._cache_bytes += body.size
        while len(self._cache) > _LIMITS['cache_entries'] or self._cache_bytes > _LIMITS['cache_bytes']:
            _, evicted = self._cache.popitem(last=False)
            self._cache_bytes -= evicted.size
            evicted.stream.close()
        return body, link

    def _expire_cache(self):
        now = self.clock()
        for key, body in tuple(self._cache.items()):
            if body.expires <= now:
                del self._cache[key]
                self._cache_bytes -= body.size
                body.stream.close()

    def _download(self, url, name, link, maximum, access, deadline):
        stream = TemporaryFile(dir=self.mediator.trust_store.root)
        try:
            size, digest = self._read_origin(url, name, link, maximum, access, deadline, stream)
            if link is None:
                stream.seek(0)
                catalog = self._catalog(name, stream.read())
                stream.seek(0)
                stream.write(catalog)
                stream.truncate()
                size, digest = len(catalog), hashlib.sha256(catalog).hexdigest()
            elif digest != link.sha256:
                raise PackageMediatorError(502, 'PACKAGE_HASH_MISMATCH')
            return _Body(stream, size, digest, self.clock() + _LIMITS['cache_seconds'])
        except BaseException:
            stream.close()
            raise

    def _read_origin(self, url, name, link, maximum, access, deadline, stream):
        filename = link.filename if link else None
        for hop in range(_LIMITS['redirects'] + 1):
            with self._condition:
                if self._state != 'open':
                    raise PackageMediatorError(403, 'PACKAGE_SESSION_CLOSED')
            self._expired(deadline)
            host, _ = _origin_url(url, name, filename)
            if host not in self.policy.profile.allowed_registries:
                raise PackageMediatorError(403, 'PACKAGE_ORIGIN_NOT_ALLOWED')
            access.initial_origin = access.initial_origin or host
            access.final_origin = host
            with self.mediator.origin.fetch(url, deadline, control=self._origin_control) as (status, header_pairs, read):
                access.origin_status = status
                if status == 404:
                    self._not_found += 1
                    raise PackageMediatorError(404, 'PACKAGE_ORIGIN_NOT_FOUND')
                if status in (301, 302, 303, 307, 308) and hop < _LIMITS['redirects']:
                    loc = self._origin_header(header_pairs, 'location')
                    if (not loc or len(loc) > 2048 or not loc.isascii() or loc.startswith('//')
                            or any(ord(char) <= 32 or ord(char) >= 127 for char in loc)
                            or any(char in loc for char in '\\%?#')
                            or any(part in ('.', '..') for part in loc.split('/'))):
                        raise PackageMediatorError(403, 'PACKAGE_ORIGIN_NOT_ALLOWED')
                    url = urljoin(url, loc)
                    access.redirects += 1
                    continue
                if status != 200:
                    raise PackageMediatorError(502, 'PACKAGE_ORIGIN_STATUS')
                return self._copy_origin(header_pairs, read, stream, maximum, access, deadline, link is not None)
        raise PackageMediatorError(502, 'PACKAGE_ORIGIN_STATUS')

    @staticmethod
    def _origin_header(pairs, key):
        values = [value for name, value in pairs if name.lower() == key]
        if len(values) > 1:
            raise PackageMediatorError(502, 'PACKAGE_ORIGIN_FRAMING')
        return values[0] if values else None

    def _copy_origin(self, headers, read, stream, maximum, access, deadline, wheel):
        encoding = self._origin_header(headers, 'content-encoding')
        length = self._origin_header(headers, 'content-length')
        transfer = self._origin_header(headers, 'transfer-encoding')
        budget = _LIMITS['wheel_total'] if wheel else _LIMITS['catalog_total']
        counter = '_wheel_bytes' if wheel else '_catalog_bytes'
        if ((encoding is not None and encoding.lower() != 'identity')
                or (transfer is not None and (transfer.lower() != 'chunked' or length is not None))
                or (length is not None and not re.fullmatch(r'[0-9]{1,16}', length))):
            raise PackageMediatorError(502, 'PACKAGE_ORIGIN_FRAMING')
        total = 0
        digest = hashlib.sha256()
        if length is not None and int(length) > min(maximum, budget - getattr(self, counter)):
            raise PackageMediatorError(429, 'PACKAGE_ORIGIN_LIMIT')
        while length is None or total < int(length):
            self._expired(deadline)
            limit = min(65536, maximum - total + 1, budget - getattr(self, counter) + 1)
            if length is not None:
                limit = min(limit, int(length) - total)
            chunk = read(max(1, limit))
            if not chunk:
                break
            total += len(chunk)
            access.upstream_bytes += len(chunk)
            setattr(self, counter, getattr(self, counter) + len(chunk))
            if total > maximum or getattr(self, counter) > budget:
                raise PackageMediatorError(429, 'PACKAGE_ORIGIN_LIMIT')
            digest.update(chunk)
            stream.write(chunk)
        if length is not None and total != int(length):
            raise PackageMediatorError(502, 'PACKAGE_ORIGIN_FRAMING')
        return total, digest.hexdigest()

    def _catalog(self, name, data):
        parser = _CatalogParser(name, self.policy.profile.allowed_registries)
        try:
            parser.feed(data.decode('utf-8'))
            parser.close()
        except (UnicodeError, ValueError) as error:
            if isinstance(error, PackageMediatorError):
                raise
            raise PackageMediatorError(502, 'PACKAGE_CATALOG_INVALID') from None
        links = sorted(parser.links.values(), key=lambda link: link.filename)
        if any(self._links.get(link.filename, link) != link for link in links):
            raise PackageMediatorError(502, 'PACKAGE_CATALOG_CONFLICT')
        self._links.update((link.filename, link) for link in links)
        return _json_bytes({'schema_version': 1, 'name': name, 'files': [
            {'filename': link.filename, 'sha256': link.sha256, 'registry': link.registry} for link in links
        ]})

    def _complete_delivery(self, link, body, sequence, deadline):
        names = ()
        if self.inspect_wheel is not None and link.sha256 not in self._inspected:
            if len(self._inspected) >= _LIMITS['inspections']:
                raise PackageMediatorError(429, 'PACKAGE_INSPECTION_LIMIT')
            body.stream.seek(0)
            inspected = self.inspect_wheel(link, body.stream, deadline, self._charge_inspection)
            names = tuple(islice(inspected, _LIMITS['arcs'] + 1))
            self._inspected.add(link.sha256)
        self._expired(deadline)
        with self._condition:
            if self._state not in ('open', 'finishing'):
                return
            if any(type(name) is not str or len(name) > 128 or not re.fullmatch(_NAME, name) for name in names):
                raise PackageMediatorError(502, 'PACKAGE_METADATA_INVALID')
            if (self._arcs + len(names) > _LIMITS['arcs']
                    or len(self._allowed_names.keys() | set(names)) > _LIMITS['names']):
                raise PackageMediatorError(429, 'PACKAGE_INSPECTION_LIMIT')
            self._arcs += len(names)
            for name in names:
                self._allowed_names.setdefault(name, link.sha256)
            self._receipts[(link.filename, link.sha256)] = DeliveryReceipt(
                self.run_id, self.attempt_id, self.manifest.manifest_sha256, self.policy_sha, self.route_sha,
                link.name, link.filename, link.registry, link.sha256, body.size, sequence,
            )

    def _charge_inspection(self, size):
        if type(size) is not int or size < 0:
            raise PackageMediatorError(502, 'PACKAGE_METADATA_INVALID')
        self._inspection_bytes += size
        if self._inspection_bytes > _LIMITS['inspection_bytes']:
            raise PackageMediatorError(429, 'PACKAGE_INSPECTION_LIMIT')

    def _abort(self, *, keep=None, failure=None):
        with self._condition:
            if self._state == 'revoked':
                return
            self._state = 'revoked'
            self._failure = failure or PackageMediatorError(403, 'PACKAGE_SESSION_CLOSED')
            self._receipts.clear()
            self._origin_control.cancel()
            self._listener.close()
            for conn in self._connections:
                if conn is not keep:
                    with suppress(OSError):
                        conn.shutdown(socket.SHUT_RDWR)
            self._condition.notify_all()

    def _retire_locked(self):
        if self._cleaned and not self._released and self._state in ('sealed', 'revoked'):
            self.mediator._release(self.run_id)
            self._released = True

    def _cleanup(self, *, finalizing=False):
        with self._condition:
            may_cleanup = self._state == 'revoked' or (finalizing and self._state == 'finishing')
            if self._cleaned or self._cleaning or self._connections or not may_cleanup:
                return
            self._cleaning = True
        cleaned = False
        try:
            for body in self._cache.values():
                body.stream.close()
            self._cache.clear()
            self._directory.cleanup()
            cleaned = True
        except OSError:
            self._abort(failure=PackageMediatorError(503, 'PACKAGE_INFRA_ERROR'))
        finally:
            with self._condition:
                self._cleaning = False
                self._cleaned = cleaned
                self._retire_locked()
                self._condition.notify_all()

    def revoke(self):
        self._abort()
        self._cleanup()

    def finish(self):
        owns_finish = False
        try:
            with self._condition:
                if self._state != 'open':
                    raise self._failure or PackageMediatorError(403, 'PACKAGE_SESSION_CLOSED')
                owns_finish = True
                self._expired(self._deadline)
                self._state = 'finishing'
                self._listener.close()
                self._condition.notify_all()
                deadline = self._active_deadline or self._deadline
                while self._state == 'finishing' and self._active_deadline is not None:
                    self._condition.wait(_remaining(deadline, self.clock))
                while self._state == 'finishing' and self._connections:
                    for conn in self._connections:
                        with suppress(OSError):
                            conn.shutdown(socket.SHUT_RDWR)
                    self._condition.wait(_remaining(deadline, self.clock))
                if self._state == 'revoked':
                    raise self._failure
                self._expired(deadline)
            self._cleanup(finalizing=True)
            with self._condition:
                if self._state == 'revoked':
                    raise self._failure
                if not self._cleaned:
                    raise PackageMediatorError(503, 'PACKAGE_INFRA_ERROR')
                self._expired(deadline)
                self._state = 'sealed'
                self._retire_locked()
                return tuple(sorted(self._receipts.values(), key=lambda value: (value.name, value.filename)))
        except (PackageMediatorError, OSError) as exc:
            failure = exc if isinstance(exc, PackageMediatorError) else PackageMediatorError(503, 'PACKAGE_INFRA_ERROR')
            if owns_finish:
                self._abort(failure=failure)
                self._cleanup()
            raise failure from None
