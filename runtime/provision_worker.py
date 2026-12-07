"""Worker declarativo para resolução de wheels no runtime provision."""
from base64 import urlsafe_b64encode
import csv
from dataclasses import dataclass
from email import policy as email_policy
from email.parser import HeaderParser
import hashlib
import http.client
import io
import itertools
import json
from pathlib import Path
import platform
import re
import socket
import stat
import struct
import sys
import zipfile
import zlib

if __name__ == '__main__':
    # O modo -I ignora o diretório do script. Somente a cópia fixa de T1 entra no sys.path.
    sys.path.insert(0, '/opt/udh/provision_lib')

from udh.dependencies.dependency_policy import (
    DependencyPolicyError, _parse_wheel_tags, get_builtin_dependency_profile, normalize_package_name,
    parse_strict_version, parse_untrusted_manifest, parse_version_specifier, pep440_key,
    validate_lockfile, version_satisfies_specifier,
)
from udh.core.domain import require_canonical_uuid, strict_json_loads

MIB = 2**20
JSON_LIMIT = 256 * 2**10
FRAME_JSON_LIMIT = 384 * 2**10
MAGIC = b'UDHPROV1'
REQUEST_IDENTITY = (
    'schema_version', 'run_id', 'attempt_id', 'manifest_sha256', 'policy_sha256',
    'route_policy_sha256', 'target_python_version',
)
SHA = re.compile('[0-9a-f]{64}')
EXTRA = re.compile('[a-z0-9]+(?:-[a-z0-9]+)*')
SEGMENT = re.compile('[A-Za-z0-9_.+-]{1,255}')
REQUIREMENT = re.compile(r'([A-Za-z0-9][A-Za-z0-9._-]{0,127})[ \t]*(.*)')
COMPARISON = re.compile(r'(==|!=|>=|<=|~=|<|>)[ \t]*([^ \t,]+)')
EXTRA_MARKER = re.compile(r'''extra[ \t]*==[ \t]*(['"])([a-z0-9]+(?:-[a-z0-9]+)*)\1''')
LOCAL_HEADER = struct.Struct('<4s5H3I2H')
NATIVE_SUFFIXES = (
    '.a', '.so', '.o', '.obj', '.lib', '.pyd', '.dll', '.dylib', '.exe', '.com', '.bat',
    '.cmd', '.msi', '.wasm', '.sh', '.bash', '.ps1', '.pyc', '.pyo', '.pth',
)
NATIVE_MAGIC = (
    b'#!', b'\x7fELF', b'MZ', b'!<arch>\n', b'\0asm',
    b'\xfe\xed\xfa\xce', b'\xce\xfa\xed\xfe', b'\xfe\xed\xfa\xcf', b'\xcf\xfa\xed\xfe',
    b'\xca\xfe\xba\xbe', b'\xbe\xba\xfe\xca', b'\xca\xfe\xba\xbf', b'\xbf\xba\xfe\xca',
)
INSTALL_NAMES = {
    'setup.py', 'setup.cfg', 'pyproject.toml', 'install.py', 'preinstall.py', 'postinstall.py',
    'sitecustomize', 'sitecustomize.py', 'usercustomize', 'usercustomize.py',
}
WORKER_PROTECTED = frozenset({'sitecustomize', 'usercustomize', 'unittest', 'udh'})


class WheelIncompatible(ValueError):
    """Wheel fora do contrato; o resolvedor pode tentar o próximo candidato."""


class NoSolution(ValueError):
    """Não há solução suportada dentro dos limites da tentativa."""


def canonical_json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def sha_bytes(value):
    return hashlib.sha256(value).hexdigest()


def package_version(name, filename):
    if (type(filename) is not str or len(filename) > 200 or '..' in filename
            or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._+-]*\.whl', filename)):
        raise WheelIncompatible
    parts = filename.split('-')
    if len(parts) not in (5, 6):
        raise WheelIncompatible
    version = parse_strict_version(parts[1]).raw
    py, abi, platform_tag = _parse_wheel_tags(filename, expected_name=name, expected_version=version)
    if 'py3' not in py.split('.') or abi != 'none' or platform_tag != 'any':
        raise WheelIncompatible
    return version, frozenset(f'{part}-none-any' for part in py.split('.'))


def _specifier(value):
    clauses = [COMPARISON.fullmatch(clause.strip(' \t')) for clause in value.split(',')]
    if not 1 <= len(clauses) <= 4 or any(clause is None for clause in clauses):
        raise WheelIncompatible
    compact = ','.join(''.join(clause.groups()) for clause in clauses)
    parse_version_specifier(compact)
    return compact


def _requirement(value, extras):
    requirement, separator, marker = value.partition(';')
    match = REQUIREMENT.fullmatch(requirement.strip(' \t'))
    if match is None:
        raise WheelIncompatible
    name, specifier = match.groups()
    name = normalize_package_name(name)
    specifier = specifier.strip(' \t')
    if specifier.startswith('(') and specifier.endswith(')'):
        specifier = specifier[1:-1]
        if not specifier.strip(' \t'):
            raise WheelIncompatible
    specifier = _specifier(specifier) if specifier else ''
    if separator:
        condition = EXTRA_MARKER.fullmatch(marker.strip(' \t'))
        if condition is None or condition[2] not in extras:
            raise WheelIncompatible
        return None
    return name, specifier


def _headers(raw):
    text = raw.decode('utf-8', errors='strict')
    if re.search(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]|\r(?!\n)', text):
        raise WheelIncompatible
    headers = HeaderParser(policy=email_policy.default).parsestr(text)
    if headers.defects:
        raise WheelIncompatible
    # raw_items evita que encoded-words convertam campos declarativos em outra gramática.
    result = {}
    for name, value in headers.raw_items():
        value = re.sub(r'\r?\n[ \t]+', ' ', value).strip(' \t')
        result.setdefault(name.lower(), []).append(value)
    return result


def _one(headers, name, *, optional=False):
    matches = headers.get(name, ())
    if not matches and optional:
        return None
    if len(matches) != 1 or not matches[0]:
        raise WheelIncompatible
    return matches[0]


def _metadata(files, name, version, tags, target_version):
    wheel = _headers(files['WHEEL'])
    wheel_tags = wheel.get('tag', ())
    if (not re.fullmatch(r'1\.[0-9]+', _one(wheel, 'wheel-version'))
            or _one(wheel, 'root-is-purelib').lower() != 'true'
            or tags != set(wheel_tags) or len(tags) != len(wheel_tags)):
        raise WheelIncompatible
    metadata = _headers(files['METADATA'])
    if (not re.fullmatch(r'[0-9]+\.[0-9]+', _one(metadata, 'metadata-version'))
            or normalize_package_name(_one(metadata, 'name')) != name
            or _one(metadata, 'version') != version):
        raise WheelIncompatible
    target = _one(metadata, 'requires-python', optional=True)
    if target is not None and not version_satisfies_specifier(target_version, _specifier(target)):
        raise WheelIncompatible
    extras = metadata.get('provides-extra', ())
    declared_extras = set(extras)
    if (len(declared_extras) != len(extras)
            or any(len(extra) > 128 or not EXTRA.fullmatch(extra) for extra in extras)):
        raise WheelIncompatible
    dependencies = []
    for value in metadata.get('requires-dist', ()):
        parsed = _requirement(value, declared_extras)
        if parsed is not None:
            dependencies.append(parsed)
            if len(dependencies) > 512:
                raise NoSolution
    return tuple(dependencies)


def _read_exact(stream, size):
    raw = stream.read(size)
    if len(raw) != size:
        raise WheelIncompatible
    return raw


def _bound_zip_directory(stream):
    """Conta os cabeçalhos antes de ZipFile materializar a lista de entradas."""
    end = zipfile._EndRecData(stream)
    if end is None:
        raise WheelIncompatible
    count = end[zipfile._ECD_ENTRIES_TOTAL]
    start = end[zipfile._ECD_OFFSET]
    stop = start + end[zipfile._ECD_SIZE]
    if (not 0 < count <= 4096 or stop != end[zipfile._ECD_LOCATION]
            or end[zipfile._ECD_DISK_NUMBER] or end[zipfile._ECD_DISK_START]
            or count != end[zipfile._ECD_ENTRIES_THIS_DISK]):
        raise WheelIncompatible
    stream.seek(0, io.SEEK_END)
    trailer_bytes = min(stream.tell(), zipfile.sizeEndCentDir + zipfile.ZIP_MAX_COMMENT)
    stream.seek(-trailer_bytes, io.SEEK_END)
    trailer = _read_exact(stream, trailer_bytes)
    signature = trailer.rfind(zipfile.stringEndArchive)
    if signature < 0 or len(trailer) - signature != zipfile.sizeEndCentDir + end[zipfile._ECD_COMMENT_SIZE]:
        raise WheelIncompatible
    stream.seek(start)
    for _ in range(count):
        if stream.tell() + zipfile.sizeCentralDir > stop:
            raise WheelIncompatible
        fields = struct.unpack(zipfile.structCentralDir, _read_exact(stream, zipfile.sizeCentralDir))
        if fields[0] != zipfile.stringCentralDir:
            raise WheelIncompatible
        stream.seek(sum(fields[12:15]), io.SEEK_CUR)
    if stream.tell() != stop:
        raise WheelIncompatible
    return start


def _payload_layout(stream, info):
    stream.seek(info.header_offset)
    magic, version, flags, method, _, _, crc, compressed, size, name_len, extra_len = LOCAL_HEADER.unpack(
        _read_exact(stream, LOCAL_HEADER.size),
    )
    name = _read_exact(stream, name_len)
    extra = _read_exact(stream, extra_len)
    if (magic != b'PK\x03\x04' or flags != info.flag_bits or flags & ~0x80e
            or method != info.compress_type or name != info.orig_filename.encode('ascii')):
        raise WheelIncompatible
    data_start = stream.tell()
    data_end = data_start + info.compress_size
    if data_end > info._end_offset:
        raise WheelIncompatible
    zip64 = 0xffffffff in (size, compressed)
    if zip64:
        # O campo local ZIP64 vem na ordem tamanho original, tamanho comprimido.
        fields = {}
        while extra:
            if len(extra) < 4:
                raise WheelIncompatible
            key, length = struct.unpack('<HH', extra[:4])
            if length > len(extra) - 4 or key in fields:
                raise WheelIncompatible
            fields[key], extra = extra[4:4 + length], extra[4 + length:]
        extended = fields.get(1, b'')
        if version < 45 or len(extended) != 8 * ((size == 0xffffffff) + (compressed == 0xffffffff)):
            raise WheelIncompatible
        sizes = iter(value for (value,) in struct.iter_unpack('<Q', extended))
        size = next(sizes) if size == 0xffffffff else size
        compressed = next(sizes) if compressed == 0xffffffff else compressed
    if flags & 8:
        stream.seek(data_end)
        descriptor = _read_exact(stream, info._end_offset - data_end) if info._end_offset - data_end in (
            (20, 24) if zip64 else (12, 16)
        ) else b''
        size_struct = struct.Struct('<IQQ' if zip64 else '<III')
        if len(descriptor) == size_struct.size + 4 and descriptor.startswith(b'PK\x07\x08'):
            descriptor = descriptor[4:]
        if (len(descriptor) != size_struct.size
                or size_struct.unpack(descriptor) != (info.CRC, info.compress_size, info.file_size)
                or crc not in (0, info.CRC) or compressed not in (0, info.compress_size)
                or size not in (0, info.file_size)):
            raise WheelIncompatible
    elif (data_end != info._end_offset
          or (crc, compressed, size) != (info.CRC, info.compress_size, info.file_size)):
        raise WheelIncompatible
    stream.seek(data_start)


def _decompress(stream, info):
    remaining = info.compress_size
    if info.compress_type == zipfile.ZIP_STORED:
        if remaining != info.file_size:
            raise WheelIncompatible
        while remaining:
            data = _read_exact(stream, min(remaining, 65536))
            remaining -= len(data)
            yield data
        return
    decoder = zlib.decompressobj(-15)
    while remaining and not decoder.eof:
        chunk = _read_exact(stream, min(remaining, 65536))
        remaining -= len(chunk)
        while chunk:
            yield decoder.decompress(chunk, 65536)
            if decoder.unused_data:
                raise WheelIncompatible
            chunk = decoder.unconsumed_tail
    while not decoder.eof:
        output = decoder.decompress(b'', 65536)
        if not output:
            break
        yield output
    if remaining or not decoder.eof:
        raise WheelIncompatible


def _read_member(stream, info, *, capture, charge):
    _payload_layout(stream, info)
    digest = hashlib.sha256()
    head = bytearray()
    raw = bytearray()
    size = crc = 0
    for data in _decompress(stream, info):
        size += len(data)
        charge(len(data))
        if size > info.file_size:
            raise WheelIncompatible
        crc = zlib.crc32(data, crc)
        digest.update(data)
        if len(head) < 8:
            head.extend(data[:8 - len(head)])
        if capture:
            raw.extend(data)
    if size != info.file_size or crc != info.CRC or head.startswith(NATIVE_MAGIC):
        raise WheelIncompatible
    return urlsafe_b64encode(digest.digest()).rstrip(b'=').decode('ascii'), bytes(raw)


def _path(info, protected):
    name = info.orig_filename
    directory = info.is_dir()
    path = name.removesuffix('/')
    parts = path.split('/')
    if (info.filename != name or not 0 < len(path) <= 4095
            or any(not SEGMENT.fullmatch(part) or part in ('.', '..') or part.endswith('.') for part in parts)):
        raise WheelIncompatible
    mode = info.external_attr >> 16
    kind = stat.S_IFMT(mode)
    if (kind not in (0, stat.S_IFDIR if directory else stat.S_IFREG)
            or (info.external_attr & 0x10 and not directory)
            or (not directory and mode & 0o7111) or (directory and info.file_size)):
        raise WheelIncompatible
    folded = path.lower().split('/')
    shadows = (directory or len(parts) > 1 or folded[0].endswith('.py'))
    if (any(part.endswith(('.data', *NATIVE_SUFFIXES)) or '.so.' in part or part in INSTALL_NAMES
            for part in folded) or folded[0] in WORKER_PROTECTED
            or (shadows and folded[0].removesuffix('.py') in protected)):
        raise WheelIncompatible
    return path, directory


def merge_paths(target, paths):
    """Permite diretórios compartilhados de grafia idêntica, nunca arquivos compartilhados."""
    for key, entry in paths.items():
        previous = target.get(key)
        if previous is not None and (not entry[1] or previous != entry):
            raise WheelIncompatible
    added = {key for key in paths if key not in target}
    target.update(paths)
    try:
        ordered = sorted(target, key=lambda path: path.split('/'))
        for left, right in itertools.pairwise(ordered):
            left_name, left_directory = target[left]
            right_name, _ = target[right]
            for a, b in zip(left_name.split('/'), right_name.split('/')):
                if a.lower() != b.lower():
                    break
                if a != b:
                    raise WheelIncompatible
            if not left_directory and right.startswith(left + '/'):
                raise WheelIncompatible
    except WheelIncompatible:
        for key in added:
            del target[key]
        raise
    return added


def _check_record(raw, files, record_path):
    records = set()
    for row in csv.reader(io.StringIO(raw.decode('utf-8', errors='strict'), newline=''), strict=True):
        if len(row) != 3:
            raise WheelIncompatible
        path, digest, size = row
        if path in records or path not in files:
            raise WheelIncompatible
        records.add(path)
        if path == record_path:
            if digest or size:
                raise WheelIncompatible
        elif (digest, size) != files[path]:
            raise WheelIncompatible
    if records != files.keys():
        raise WheelIncompatible


@dataclass(frozen=True)
class WheelInspection:
    requirements: tuple
    paths: dict
    unpacked_bytes: int


def inspect_wheel(stream, *, name, filename, target_version, protected, charge):
    """Inspeciona o ZIP sem instalar, extrair ou importar qualquer conteúdo."""
    try:
        version, tags = package_version(name, filename)
        directory_start = _bound_zip_directory(stream)
        with zipfile.ZipFile(stream) as archive:
            entries = archive.infolist()
            if archive.start_dir != directory_start or min(entry.header_offset for entry in entries) != 0:
                raise WheelIncompatible
            return _inspect_entries(stream, entries, name, version, tags, target_version, protected, charge)
    except (zipfile.BadZipFile, UnicodeError, struct.error, zlib.error, csv.Error,
            DependencyPolicyError, KeyError, OSError, OverflowError) as exc:
        raise WheelIncompatible from exc


def _inspect_entries(stream, entries, name, version, tags, target_version, protected, charge):
    paths = {}
    files = {}
    metadata = {}
    dist_info = None
    total = 0
    for info in entries:
        path, directory = _path(info, protected)
        key = path.lower()
        if key in paths:
            raise WheelIncompatible
        paths[key] = (path, directory)
        components = path.split('/')
        by_suffix = [i for i, part in enumerate(components) if part.lower().endswith('.dist-info')]
        metadata_name = None
        if by_suffix:
            root = components[0]
            if by_suffix != [0] or not root.endswith('.dist-info') or (dist_info is not None and dist_info != root):
                raise WheelIncompatible
            split = root[:-10].rsplit('-', 1)
            if len(split) != 2 or normalize_package_name(split[0]) != name or split[1] != version:
                raise WheelIncompatible
            dist_info = root
            if info.file_size > JSON_LIMIT:
                raise WheelIncompatible
            if len(components) == 2:
                member = components[1]
                if member in {'WHEEL', 'METADATA', 'RECORD'}:
                    metadata_name = member
                elif member.lower() == 'entry_points.txt':
                    metadata_name = 'entry_points.txt'
        total += info.file_size
        if (info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                or total > 64 * MIB or info.file_size > 100 * info.compress_size):
            raise WheelIncompatible
        digest, raw = _read_member(stream, info, capture=metadata_name is not None, charge=charge)
        if not directory:
            files[path] = (f'sha256={digest}', str(info.file_size))
            if metadata_name is not None:
                metadata[metadata_name] = raw
    if not {'WHEEL', 'METADATA', 'RECORD'} <= metadata.keys():
        raise WheelIncompatible
    merge_paths({}, paths)
    if 'entry_points.txt' in metadata:
        # Entradas de instalação registradas são executáveis no consumidor.
        if re.search(r'(?im)^[ \t]*\[[ \t]*(console_scripts|gui_scripts)[ \t]*\]',
                     metadata['entry_points.txt'].decode('utf-8', errors='strict')):
            raise WheelIncompatible
    _check_record(metadata['RECORD'], files, f'{dist_info}/RECORD')
    return WheelInspection(_metadata(metadata, name, version, tags, target_version), paths, total)


@dataclass(frozen=True)
class Candidate:
    name: str
    version: str
    filename: str
    sha256: str
    registry: str

    def lock_entry(self, size):
        return {
            'name': self.name, 'version': self.version, 'filename': self.filename,
            'sha256': self.sha256, 'registry': self.registry, 'size_bytes': size,
            'artifact_kind': 'wheel', 'requires_install_script': False,
        }


def matches(version, specifiers):
    return all(not value or version_satisfies_specifier(version, value) for value in specifiers)


def lock_payload(profile, packages):
    return {
        'schema_version': 1, 'ecosystem': profile.ecosystem, 'stack_profile': profile.stack_profile,
        'policy_sha256': profile.policy_sha256, 'packages': packages,
    }


def resolve_packages(manifest, profile, catalogue, load):
    """Busca limitada com retrocesso e checagem de conflitos após cada atribuição."""
    assigned = {}
    catalogs = {}
    examined = 0

    paths = {}

    def search(total_size):
        nonlocal examined
        constraints = {dep.name: [dep.specifier] for dep in manifest.dependencies}
        for _, inspection in assigned.values():
            for name, specifier in inspection.requirements:
                constraints.setdefault(name, []).append(specifier)
        if len(constraints) > min(64, profile.max_packages):
            return None
        if any(not matches(entry['version'], constraints[name]) for name, (entry, _) in assigned.items()):
            return None
        pending = constraints.keys() - assigned.keys()
        if not pending:
            return [assigned[name][0] for name in sorted(assigned)]
        name = min(pending)
        if name not in catalogs:
            candidates = sorted(catalogue(name), key=lambda c: (c.version, c.filename, c.sha256))
            catalogs[name] = sorted(candidates, key=lambda c: pep440_key(c.version), reverse=True)
        for candidate in catalogs[name]:
            if not matches(candidate.version, constraints[name]):
                continue
            examined += 1
            if examined > 128:
                raise NoSolution
            loaded = load(candidate)
            if loaded is None:
                continue
            entry, inspection = loaded
            combined_size = total_size + entry['size_bytes']
            if combined_size > profile.max_total_bytes:
                continue
            try:
                added = merge_paths(paths, inspection.paths)
            except WheelIncompatible:
                continue
            assigned[name] = loaded
            solution = search(combined_size)
            if solution is not None:
                return solution
            del assigned[name]
            for key in added:
                del paths[key]
        return None

    result = search(0)
    if result is None:
        raise NoSolution
    return validate_lockfile(lock_payload(profile, result), profile=profile)


class UnixHTTPConnection(http.client.HTTPConnection):
    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect('/provision-ipc/packages.sock')


class PackageClient:
    def __init__(self, token, profile, target_python_version, wheel_dir):
        self.token = token
        self.profile = profile
        self.version = target_python_version
        self.wheel_dir = wheel_dir
        self.unpacked = self.arcs = 0
        self.loaded = {}
        self.protected = sys.stdlib_module_names | WORKER_PROTECTED

    def _get(self, target, limit, consume):
        conn = UnixHTTPConnection('packages', timeout=30)
        try:
            conn.request('GET', target, headers={
                'Authorization': f'Bearer {self.token}', 'Connection': 'close', 'Host': 'packages',
            })
            with conn.getresponse() as response:
                if response.status == 404:
                    return None
                if response.status == 429:
                    raise NoSolution
                if response.status == 502 and response.read(257) == b'{"reason_code":"PACKAGE_CATALOG_LIMIT"}':
                    raise NoSolution
                lengths = response.headers.get_all('Content-Length', ())
                if (response.status != 200 or response.chunked or len(lengths) != 1
                        or not re.fullmatch('[0-9]{1,10}', lengths[0])):
                    raise ValueError
                size = int(lengths[0])
                if not 0 < size <= limit:
                    raise NoSolution
                return consume(response, size)
        finally:
            conn.close()

    def catalogue(self, name):
        payload = self._get(f'/v1/simple/{name}/', 16 * MIB, _read_exact)
        if payload is None:
            return ()
        data = strict_json_loads(payload.decode(), 'Catálogo de pacotes')
        if (type(data) is not dict or data.keys() != {'schema_version', 'name', 'files'}
                or type(data['schema_version']) is not int or data['schema_version'] != 1
                or data['name'] != name or type(data['files']) is not list or len(data['files']) > 512):
            raise ValueError
        candidates = []
        for link in data['files']:
            if (type(link) is not dict or link.keys() != {'filename', 'sha256', 'registry'}
                    or type(link['sha256']) is not str or not SHA.fullmatch(link['sha256'])
                    or link['registry'] not in self.profile.allowed_registries):
                raise ValueError
            try:
                version, _ = package_version(name, link['filename'])
            except (DependencyPolicyError, WheelIncompatible):
                continue
            candidates.append(Candidate(name, version, link['filename'], link['sha256'], link['registry']))
        return candidates

    def _charge(self, size):
        self.unpacked += size
        if self.unpacked > 256 * MIB:
            raise NoSolution

    def load(self, candidate):
        if candidate in self.loaded:
            return self.loaded[candidate]
        digest = candidate.sha256
        path = self.wheel_dir / f'{digest}.whl'

        def copy(response, size):
            hashed = hashlib.sha256()
            remaining = size
            # Cada GET precisa ser concluído, mesmo quando outro link aponta para o mesmo blob.
            with (path.open('xb') if not path.exists() else open('/dev/null', 'wb')) as destination:
                while remaining:
                    chunk = _read_exact(response, min(65536, remaining))
                    remaining -= len(chunk)
                    hashed.update(chunk)
                    destination.write(chunk)
            if hashed.hexdigest() != digest or path.stat().st_size != size:
                raise ValueError
            return size

        size = self._get(f'/v1/wheels/{digest}/{candidate.filename}', self.profile.max_package_bytes, copy)
        loaded = None
        if size is not None:
            try:
                with path.open('rb') as stream:
                    inspection = inspect_wheel(
                        stream, name=candidate.name, filename=candidate.filename, target_version=self.version,
                        protected=self.protected, charge=self._charge,
                    )
            except WheelIncompatible:
                pass
            else:
                self.arcs += len(inspection.requirements)
                if self.arcs > 512:
                    raise NoSolution
                loaded = candidate.lock_entry(size), inspection
        self.loaded[candidate] = loaded
        return loaded


def _load_request():
    with Path('/provision-input/request.json').open('rb') as request_file:
        raw = request_file.read(JSON_LIMIT + 1)
    if len(raw) > JSON_LIMIT:
        raise ValueError
    snapshot = strict_json_loads(raw.decode(), 'Pedido de provisionamento')
    if (type(snapshot) is not dict or snapshot.keys() != {*REQUEST_IDENTITY, 'manifest_payload', 'profile_payload'}
            or raw != canonical_json(snapshot) or type(snapshot['schema_version']) is not int
            or snapshot['schema_version'] != 1 or snapshot['target_python_version'] != platform.python_version()):
        raise ValueError
    require_canonical_uuid(snapshot['run_id'], 'Run de provisionamento')
    require_canonical_uuid(snapshot['attempt_id'], 'Tentativa de provisionamento')
    profile = get_builtin_dependency_profile(snapshot['profile_payload']['stack_profile'])
    manifest = parse_untrusted_manifest(snapshot['manifest_payload'], profile=profile)
    if (not profile.allow_external_packages or not manifest.dependencies
            or canonical_json(profile.to_dict()) != canonical_json(snapshot['profile_payload'])
            or manifest.to_payload_dict() != snapshot['manifest_payload']
            or manifest.manifest_sha256 != snapshot['manifest_sha256']
            or profile.policy_sha256 != snapshot['policy_sha256']
            or not SHA.fullmatch(snapshot['route_policy_sha256'])):
        raise ValueError
    grant = sys.stdin.buffer.readline(513)
    if len(grant) > 512 or not grant.endswith(b'\n'):
        raise ValueError
    grant = strict_json_loads(grant.decode(), 'Autorização de provisionamento')
    if (type(grant) is not dict or grant.keys() != {'schema_version', 'attempt_id', 'token'}
            or type(grant['schema_version']) is not int or grant['schema_version'] != 1
            or grant['attempt_id'] != snapshot['attempt_id'] or not SHA.fullmatch(grant['token'])):
        raise ValueError
    return snapshot, profile, manifest, grant['token']


def _emit(snapshot, lockfile, output_dir, wheel_dir):
    payload = lockfile.to_payload_dict()
    raw_lock = canonical_json(payload)
    if len(raw_lock) > JSON_LIMIT:
        raise NoSolution
    body_sizes = {package.sha256: package.size_bytes for package in lockfile.packages}
    if len(body_sizes) != len(lockfile.packages):
        raise NoSolution
    for path in wheel_dir.iterdir():
        if path.stem not in body_sizes:
            path.unlink()
    with (output_dir / 'lockfile.json').open('xb') as lock:
        lock.write(raw_lock)
    blobs = [{'sha256': digest, 'size_bytes': size} for digest, size in sorted(body_sizes.items())]
    header = canonical_json({
        **{key: snapshot[key] for key in REQUEST_IDENTITY}, 'lockfile': payload, 'blobs': blobs,
    })
    if len(header) > FRAME_JSON_LIMIT:
        raise NoSolution
    stdout = sys.stdout.buffer
    stdout.write(MAGIC + struct.pack('>I', len(header)) + header)
    for blob in blobs:
        with (wheel_dir / f'{blob["sha256"]}.whl').open('rb') as source:
            while chunk := source.read(65536):
                stdout.write(chunk)
    stdout.flush()


def main():
    try:
        snapshot, profile, manifest, token = _load_request()
        output = Path('/provision-out')
        wheels = output / 'wheels'
        wheels.mkdir(mode=0o700)
        client = PackageClient(token, profile, snapshot['target_python_version'], wheels)
        lockfile = resolve_packages(manifest, profile, client.catalogue, client.load)
        _emit(snapshot, lockfile, output, wheels)
        return 0
    except NoSolution:
        print('NO_SUPPORTED_PACKAGE_SOLUTION', file=sys.stderr)
        return 20
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError, http.client.HTTPException):
        print('PROVISION_WORKER_FAILED', file=sys.stderr)
        return 21


if __name__ == '__main__':
    raise SystemExit(main())
