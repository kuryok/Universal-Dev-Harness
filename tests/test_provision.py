"""Testes complementares do perfil efêmero de provisionamento."""
from base64 import urlsafe_b64encode
from concurrent.futures import ThreadPoolExecutor
import csv
from dataclasses import replace
import hashlib
import io
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch
import uuid
import zipfile

from test_package_mediator import OriginFixture
from runtime.provision_worker import MAGIC, WheelIncompatible, canonical_json, inspect_wheel, lock_payload
from udh.dependencies.dependency_policy import get_builtin_dependency_profile, parse_requirements_text
from udh.dependencies.package_mediator import DeliveryReceipt, PackageMediator, PackageMediatorError, _PackageSession
from udh.dependencies.provision import ProvisionError, _ingest, provision
from udh.execution import runtime as runtime_module
from udh.execution.runtime import RuntimeIsolationError, RuntimeManager
from udh.core.trust_store import TamperingError, TrustStore, TrustStoreError


PROFILE = get_builtin_dependency_profile('python3-wheels-web-v1')


def make_wheel(name, version, *, requirements=(), extra=None, code=b'VALUE = 1\n', files=None,
               tag='py3', force_zip64=False):
    dist = name.replace('-', '_')
    info = f'{dist}-{version}.dist-info'
    metadata = f'Metadata-Version: 2.1\nName: {name}\nVersion: {version}\nRequires-Python: >= 3.0\n'
    if extra is not None:
        metadata += f'Provides-Extra: {extra}\n'
    metadata += ''.join(f'Requires-Dist: {req}\n' for req in requirements)
    entries = {
        f'{dist}/__init__.py': code,
        f'{info}/WHEEL': (
            'Wheel-Version: 1.0\nRoot-Is-Purelib: true\n' +
            ''.join(f'Tag: {part}-none-any\n' for part in tag.split('.'))
        ).encode(),
        f'{info}/METADATA': metadata.encode(),
    }
    entries.update(files or {})
    record = io.StringIO(newline='')
    csv_writer = csv.writer(record, lineterminator='\n')
    for path, raw in entries.items():
        digest = urlsafe_b64encode(hashlib.sha256(raw).digest()).rstrip(b'=').decode()
        csv_writer.writerow((path, f'sha256={digest}', len(raw)))
    csv_writer.writerow((f'{info}/RECORD', '', ''))
    entries[f'{info}/RECORD'] = record.getvalue().encode()
    result = io.BytesIO()
    with zipfile.ZipFile(result, 'w', zipfile.ZIP_DEFLATED) as archive:
        for filename, raw in entries.items():
            with archive.open(filename, 'w', force_zip64=force_zip64) as member:
                member.write(raw)
    return result.getvalue()


class WheelOrigin(OriginFixture):
    def __init__(self):
        super().__init__()
        self.responses.clear()

    def add(self, name, version, *, tag='py3', **kwargs):
        data = make_wheel(name, version, tag=tag, **kwargs)
        sha = hashlib.sha256(data).hexdigest()
        filename = f'{name.replace("-", "_")}-{version}-{tag}-none-any.whl'
        url = f'https://files.pythonhosted.org/packages/aa/{filename}'
        index = f'https://pypi.org/simple/{name}/'
        link = f'<a href="{url}#sha256={sha}">{filename}</a>'.encode()
        old = self.responses.get(index, (200, {}, b''))[2]
        self.responses[index] = (200, {}, old + link)
        self.responses[url] = (200, {}, data)
        return sha, data


class ProvisionRuntimeTests(unittest.TestCase):
    def test_generic_runtime_cannot_start_provision(self):
        manager = RuntimeManager()
        with patch('udh.execution.runtime.VALID_PROFILES', ('developer', 'artifact', 'provision')):
            with self.assertRaisesRegex(RuntimeIsolationError, 'PROVISION_EXCLUSIVE_ENTRYPOINT'):
                manager.run_container(profile='provision', command=['python3'])

    def test_pinned_consumer_uses_expected_python(self):
        manager = RuntimeManager()
        provision = manager.load_provision_manifest()
        for image in (manager.load_manifest(), manager.load_opencode_manifest(), manager.load_artifact_manifest()):
            with self.subTest(image=image.image_ref):
                version, names = manager.measure_consumer_python(image.image_ref)
                self.assertEqual(version, provision.python_version)
                self.assertIn('json', names)
                self.assertIn('unittest', names)

    def test_live_provision_profile(self):
        origin = WheelOrigin()
        digest, data = origin.add('alpha', '1.0', tag='py2.py3', code=b'raise RuntimeError("fixture")\n')
        with tempfile.TemporaryDirectory() as temporary:
            store = TrustStore(Path(temporary) / 'trust')
            verified = []
            check = runtime_module._check_provision_process

            def capture(pid, container, mounts, uid, gid):
                check(pid, container, mounts, uid, gid)
                if mounts:
                    self.assertEqual(set(mounts), {'/provision-input', '/provision-ipc'})
                    proc = Path(f'/proc/{pid}')
                    self.assertNotEqual((proc / 'ns/net').readlink(), Path('/proc/self/ns/net').readlink())
                    self.assertEqual((proc / 'net/dev').read_text().count(':'), 1)
                    size = os.statvfs(proc / 'root/provision-out')
                    self.assertEqual(size.f_blocks * size.f_frsize, 129 * 2**20)
                    verified.append(container)

            with patch.dict(os.environ, {'HTTP_PROXY': 'http://127.0.0.1:9', 'UDH_TEST_HOST_ENV': 'fixture'}):
                with patch('udh.execution.runtime._check_provision_process', side_effect=capture):
                    result = provision(
                        runtime=RuntimeManager(), mediator=PackageMediator(store, origin=origin),
                        run_id=str(uuid.uuid4()), manifest=parse_requirements_text('alpha==1.0', profile=PROFILE),
                        profile=PROFILE,
                    )
            self.assertEqual(result.lockfile.packages[0].sha256, digest)
            self.assertEqual(result.receipts[0].sha256, digest)
            self.assertEqual(store.verify_package(digest, len(data)).read_bytes(), data)
            self.assertEqual(len(verified), 1)
            final = subprocess.run(['podman', 'container', 'exists', verified[0]], timeout=5, check=False)
            self.assertEqual(final.returncode, 1)

    def test_provision_fails_closed_on_lifecycle_error(self):
        origin = WheelOrigin()
        origin.add('alpha', '1.0')
        with tempfile.TemporaryDirectory() as temporary:
            store = TrustStore(Path(temporary) / 'trust')
            check = runtime_module._check_provision_process

            def refuse(pid, container, mounts, uid, gid):
                check(pid, container, mounts, uid, gid)
                if mounts:
                    raise RuntimeIsolationError('PROVISION_MOUNT_UNVERIFIED')

            with patch('udh.execution.runtime._check_provision_process', side_effect=refuse):
                with self.assertRaisesRegex(ProvisionError, 'PROVISION_MOUNT_UNVERIFIED'):
                    provision(
                        runtime=RuntimeManager(), mediator=PackageMediator(store, origin=origin),
                        run_id=str(uuid.uuid4()), manifest=parse_requirements_text('alpha==1.0', profile=PROFILE),
                        profile=PROFILE,
                    )
            self.assertEqual(origin.calls, [])
            self.assertFalse((store.root / 'packages').exists())

    def test_provision_revokes_sealed_inventory_when_cleanup_is_uncertain(self):
        origin = WheelOrigin()
        origin.add('alpha', '1.0')
        with tempfile.TemporaryDirectory() as temporary:
            store = TrustStore(Path(temporary) / 'trust')
            finish = _PackageSession.finish
            command = subprocess.run
            sealed = []

            def capture(session):
                value = finish(session)
                sealed.append(session)
                return value

            def fail_cleanup(args, **kwargs):
                completed = command(args, **kwargs)
                if sealed and args[-3:-1] == ['container', 'exists']:
                    return subprocess.CompletedProcess(args, 0, b'', b'')
                return completed

            with patch.object(_PackageSession, 'finish', capture):
                with patch('udh.execution.runtime.subprocess.run', side_effect=fail_cleanup):
                    with self.assertRaisesRegex(ProvisionError, 'PROVISION_CLEANUP_UNVERIFIED'):
                        provision(
                            runtime=RuntimeManager(), mediator=PackageMediator(store, origin=origin),
                            run_id=str(uuid.uuid4()),
                            manifest=parse_requirements_text('alpha==1.0', profile=PROFILE), profile=PROFILE,
                        )
            self.assertFalse((store.root / 'packages').exists())
            self.assertEqual(len(sealed), 1)
            with self.assertRaises(PackageMediatorError):
                sealed[0].finish()

    def test_attach_diagnostics_are_bounded_and_stdout_remains_binary(self):
        with subprocess.Popen(
            [sys.executable, '-I', '-c', 'import sys; sys.stdout.buffer.write(b"\\xff\\x00")'],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        ) as process:
            output = io.BytesIO()
            code, diagnostic = runtime_module._provision_streams(process, output, time.monotonic() + 5)
        self.assertEqual((code, diagnostic, output.getvalue()), (0, b'', b'\xff\x00'))

        with subprocess.Popen(
            [sys.executable, '-I', '-c', 'import sys; sys.stderr.buffer.write(b"x" * (256*1024 + 1))'],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        ) as process:
            with self.assertRaisesRegex(RuntimeIsolationError, 'PROVISION_OUTPUT_LIMIT'):
                runtime_module._provision_streams(process, io.BytesIO(), time.monotonic() + 5)


class ProvisionProbeSchedulingTests(unittest.TestCase):
    def runtime(self, measure):
        runtime = Mock(spec=RuntimeManager)
        runtime.load_manifest.return_value.image_ref = 'developer-image'
        runtime.load_artifact_manifest.return_value.image_ref = 'artifact-image'
        runtime.measure_consumer_python.side_effect = measure
        return runtime

    def resolve(self, runtime, mediator):
        return provision(
            runtime=runtime, mediator=mediator, run_id=str(uuid.uuid4()),
            manifest=parse_requirements_text('', profile=PROFILE), profile=PROFILE,
        )

    def test_consumer_probes_overlap_and_preserve_image_identity(self):
        entered = threading.Barrier(2)

        def measure(image):
            entered.wait(timeout=2)
            return '3.13.5', frozenset({'json', 'os'})

        runtime = self.runtime(measure)
        mediator = Mock()
        result = self.resolve(runtime, mediator)
        self.assertEqual(result.consumer_images, ('developer-image', 'artifact-image'))
        self.assertEqual(result.target_python_version, '3.13.5')
        self.assertEqual(result.lockfile.packages, ())
        self.assertCountEqual(
            [call.args[0] for call in runtime.measure_consumer_python.call_args_list],
            ['developer-image', 'artifact-image'],
        )
        mediator.open_session.assert_not_called()
        runtime.run_provision.assert_not_called()

    def test_probe_failure_waits_for_peer_and_never_opens_session(self):
        for failing_image in ('developer-image', 'artifact-image'):
            with self.subTest(image=failing_image):
                entered = threading.Barrier(2)
                failed = threading.Event()
                release = threading.Event()
                completed = set()
                lock = threading.Lock()

                def measure(image):
                    try:
                        entered.wait(timeout=2)
                        if image == failing_image:
                            failed.set()
                            raise RuntimeIsolationError('FIXTURE_PROBE_FAILED')
                        if not release.wait(2):
                            raise AssertionError('O teste não liberou a outra sonda.')
                        return '3.13.5', frozenset({'json', 'os'})
                    finally:
                        with lock:
                            completed.add(image)

                runtime = self.runtime(measure)
                mediator = Mock()
                with ThreadPoolExecutor(max_workers=1) as executor:
                    result = executor.submit(self.resolve, runtime, mediator)
                    try:
                        self.assertTrue(failed.wait(2))
                        self.assertFalse(result.done())
                    finally:
                        release.set()
                    with self.assertRaisesRegex(RuntimeIsolationError, 'FIXTURE_PROBE_FAILED'):
                        result.result(timeout=2)
                self.assertEqual(completed, {'developer-image', 'artifact-image'})
                mediator.open_session.assert_not_called()
                runtime.run_provision.assert_not_called()

    def test_consumer_python_mismatch_is_rejected_before_session(self):
        def measure(image):
            return ('3.13.5' if image == 'developer-image' else '3.12.0'), frozenset({'os'})

        runtime = self.runtime(measure)
        mediator = Mock()
        with self.assertRaisesRegex(ProvisionError, 'PROVISION_TARGET_PYTHON_MISMATCH'):
            self.resolve(runtime, mediator)
        self.assertEqual(runtime.measure_consumer_python.call_count, 2)
        mediator.open_session.assert_not_called()
        runtime.run_provision.assert_not_called()


class ProvisionResolutionTests(unittest.TestCase):
    def setUp(self):
        temporary = self.enterContext(tempfile.TemporaryDirectory())
        self.store = TrustStore(Path(temporary) / 'trust')
        self.origin = WheelOrigin()
        self.runtime = RuntimeManager()
        self.mediator = PackageMediator(self.store, origin=self.origin)
        self.run_id = str(uuid.uuid4())
        self.attempt_id = str(uuid.uuid4())

    def resolve(self, text, profile=PROFILE):
        return provision(
            runtime=self.runtime, mediator=self.mediator, run_id=self.run_id, attempt_id=self.attempt_id,
            manifest=parse_requirements_text(text, profile=profile), profile=profile,
        )

    def test_resolver_is_deterministic(self):
        self.origin.add('alpha', '1.0.0', requirements=('Beta',))
        self.origin.add('alpha', '3.0', requirements=('ignored; python_version >= "3"',))
        self.origin.add('alpha', '1.0', requirements=('Beta ( >= 1.0 )', 'unused; extra == "demo"'), extra='demo')
        self.origin.add('alpha', '2.0', requirements=('beta>=2.0',))
        self.origin.add('beta', '2.0', requirements=('alpha<2.0',))
        result = self.resolve('alpha>=1.0')
        self.assertEqual([(pkg.name, pkg.version) for pkg in result.lockfile.packages], [
            ('alpha', '1.0'), ('beta', '2.0'),
        ])
        self.assertNotIn('https://pypi.org/simple/unused/', self.origin.calls)
        self.assertNotIn('https://pypi.org/simple/ignored/', self.origin.calls)
        self.assertEqual(result.lockfile_sha256, hashlib.sha256(result.lockfile_payload).hexdigest())
        self.assertEqual(sorted(blob.sha256 for blob in result.blobs), [blob.sha256 for blob in result.blobs])
        self.assertEqual(len(result.receipts), 2)

    def test_no_solution_has_adr025_card_and_publishes_nothing(self):
        self.origin.add('alpha', '1.0', requirements=('beta>=2.0',))
        self.origin.add('beta', '1.0')
        with self.assertRaisesRegex(ProvisionError, 'NO_SUPPORTED_PACKAGE_SOLUTION') as failure:
            self.resolve('alpha==1.0')
        self.assertFalse(failure.exception.explanation['allows_bypass'])
        self.assertIn('biblioteca padrão', failure.exception.explanation['safe_next_action'])
        self.assertFalse((self.store.root / 'packages').exists())

    def test_provision_preserves_recorded_mediator_failures_after_worker_exit(self):
        self.mediator.ipc_parent = self.store.root.parent
        containers = []
        check = runtime_module._check_provision_process

        def capture(pid, container, mounts, uid, gid):
            check(pid, container, mounts, uid, gid)
            if mounts:
                containers.append(container)

        for origin_error, reason in (
            (TimeoutError('timeout da fixture'), 'PACKAGE_REQUEST_TIMEOUT'),
            (RuntimeError('falha de infraestrutura da fixture'), 'PACKAGE_INFRA_ERROR'),
        ):
            with self.subTest(reason=reason):
                containers.clear()
                with patch.object(self.origin, 'fetch', side_effect=origin_error) as fetch:
                    with patch('udh.execution.runtime._check_provision_process', side_effect=capture):
                        with self.assertRaises(ProvisionError) as failure:
                            self.resolve('alpha==1.0')
                self.assertEqual(failure.exception.reason_code, reason)
                self.assertIsNone(failure.exception.explanation)
                self.assertEqual(fetch.call_count, 1)
                self.assertEqual(fetch.call_args.args[0], 'https://pypi.org/simple/alpha/')
                self.assertFalse((self.store.root / 'packages').exists())
                self.assertEqual(list(self.mediator.ipc_parent.glob('udh-pkgs-*')), [])
                self.assertEqual(len(containers), 1)
                cleanup = subprocess.run(['podman', 'container', 'exists', containers[0]], timeout=5, check=False)
                self.assertEqual(cleanup.returncode, 1)

    def test_worker_stderr_cannot_supply_mediator_diagnosis(self):
        self.origin.responses['https://pypi.org/simple/alpha/'] = (502, {}, b'')
        collect = runtime_module._provision_streams

        def report_timeout(process, output, deadline):
            code, diagnostic = collect(process, output, deadline)
            if code == 21:
                diagnostic = b'PACKAGE_REQUEST_TIMEOUT\n'
            return code, diagnostic

        with patch('udh.execution.runtime._provision_streams', side_effect=report_timeout):
            with self.assertRaises(ProvisionError) as failure:
                self.resolve('alpha==1.0')
        self.assertEqual(failure.exception.reason_code, 'PROVISION_WORKER_FAILED')
        self.assertFalse((self.store.root / 'packages').exists())

    def test_empty_manifest_never_uses_worker_or_mediator(self):
        with patch.object(self.runtime, 'run_provision', side_effect=AssertionError):
            with patch.object(self.mediator, 'open_session', side_effect=AssertionError):
                for profile in (PROFILE, get_builtin_dependency_profile('python3-stdlib-web-v1')):
                    with self.subTest(profile=profile.stack_profile):
                        result = self.resolve('', profile)
                        self.assertEqual(result.lockfile.packages, ())
                        self.assertEqual(result.blobs, ())
                        self.assertEqual(result.receipts, ())
                        self.assertIsNone(result.route_policy_sha256)
                        self.assertIsNone(result.provision_image_digest)
        self.assertEqual(self.origin.calls, [])

    def test_declared_target_must_match_measured_python(self):
        self.origin.add('alpha', '1.0')
        image = self.runtime.load_provision_manifest()
        with patch.object(self.runtime, 'load_provision_manifest', return_value=replace(image, python_version='3.99.0')):
            with self.assertRaisesRegex(ProvisionError, 'PROVISION_TARGET_PYTHON_MISMATCH'):
                self.resolve('alpha==1.0')
        self.assertEqual(self.origin.calls, [])

    def test_ingestion_waits_for_last_receipt(self):
        digest, data = self.origin.add('alpha', '1.0')
        inspecting = threading.Event()
        finishing = threading.Event()
        release = threading.Event()
        complete = _PackageSession._complete_delivery
        finish = _PackageSession.finish

        def wait_for_fixture(session, *args):
            inspecting.set()
            if not release.wait(10):
                raise AssertionError('O teste não liberou o recibo.')
            return complete(session, *args)

        def start_finish(session):
            finishing.set()
            return finish(session)

        with patch.object(_PackageSession, '_complete_delivery', wait_for_fixture):
            with patch.object(_PackageSession, 'finish', start_finish):
                with ThreadPoolExecutor(max_workers=1) as executor:
                    result = executor.submit(self.resolve, 'alpha==1.0')
                    try:
                        self.assertTrue(inspecting.wait(10))
                        self.assertTrue(finishing.wait(10))
                        self.assertFalse(result.done())
                        self.assertFalse((self.store.root / 'packages').exists())
                    finally:
                        release.set()
                    self.assertEqual(result.result(timeout=10).receipts[0].sha256, digest)
        self.assertEqual(self.store.verify_package(digest, len(data)).read_bytes(), data)


class ProvisionIngestionTests(unittest.TestCase):
    def setUp(self):
        temporary = self.enterContext(tempfile.TemporaryDirectory())
        self.store = TrustStore(Path(temporary) / 'trust')
        self.manifest = parse_requirements_text('alpha==1.0', profile=PROFILE)
        self.identity = {
            'schema_version': 1, 'run_id': str(uuid.uuid4()), 'attempt_id': str(uuid.uuid4()),
            'manifest_sha256': self.manifest.manifest_sha256, 'policy_sha256': PROFILE.policy_sha256,
            'route_policy_sha256': 'b' * 64, 'target_python_version': '3.13.5',
        }

    def supplied(self, name, *, requirements=(), files=None):
        raw = make_wheel(name, '1.0', requirements=requirements, files=files)
        digest = hashlib.sha256(raw).hexdigest()
        package = {
            'name': name, 'version': '1.0', 'filename': f'{name}-1.0-py3-none-any.whl',
            'registry': 'files.pythonhosted.org', 'sha256': digest, 'size_bytes': len(raw),
            'artifact_kind': 'wheel', 'requires_install_script': False,
        }
        receipt = DeliveryReceipt(
            *(self.identity[key] for key in ('run_id', 'attempt_id', 'manifest_sha256',
                                            'policy_sha256', 'route_policy_sha256')),
            name, package['filename'], package['registry'], digest, len(raw), 1,
        )
        return package, receipt, raw

    def frame(self, *supplied, changes=None):
        by_name = sorted(supplied, key=lambda item: item[0]['name'])
        by_digest = sorted(supplied, key=lambda item: item[0]['sha256'])
        header = {
            **self.identity, 'lockfile': lock_payload(PROFILE, [entry[0] for entry in by_name]),
            'blobs': [{'sha256': pkg['sha256'], 'size_bytes': pkg['size_bytes']} for pkg, _, _ in by_digest],
            **(changes or {}),
        }
        encoded = canonical_json(header)
        frame = MAGIC + struct.pack('>I', len(encoded)) + encoded + b''.join(item[2] for item in by_digest)
        return frame, tuple(entry[1] for entry in by_name)

    def ingest(self, frame, receipts):
        return _ingest(io.BytesIO(frame), self.identity, PROFILE, self.manifest, receipts, {'json'}, self.store)

    def test_output_binds_receipted_session(self):
        alpha = self.supplied('alpha')
        frame, receipts = self.frame(alpha)
        foreign = str(uuid.uuid4())
        switched, _ = self.frame(alpha, changes={'attempt_id': foreign})
        cases = (
            (frame, (), 'PROVISION_RECEIPT_MISSING'),
            (frame, (replace(receipts[0], attempt_id=foreign),), 'PROVISION_RECEIPT_INVALID'),
            (frame, (replace(receipts[0], registry='pypi.org'),), 'PROVISION_RECEIPT_MISSING'),
            (switched, receipts, 'PROVISION_OUTPUT_IDENTITY_MISMATCH'),
            (frame[:-1], receipts, 'PROVISION_OUTPUT_TRUNCATED'),
            (frame + b'\0', receipts, 'PROVISION_OUTPUT_TRAILING_BYTES'),
            (frame[:-1] + bytes([frame[-1] ^ 1]), receipts, 'PROVISION_BLOB_INTEGRITY'),
        )
        for candidate, inventory, reason in cases:
            with self.subTest(reason=reason):
                with self.assertRaisesRegex(ProvisionError, reason):
                    self.ingest(candidate, inventory)
        self.assertFalse((self.store.root / 'packages').exists())

    def test_core_revalidates_wheel_and_dependency_closure(self):
        for supplied in (
            (self.supplied('alpha', requirements=('beta',)),),
            (self.supplied('alpha'), self.supplied('beta')),
            (self.supplied('alpha', requirements=('beta>=2.0',)), self.supplied('beta')),
            (self.supplied('alpha', files={'json.py': b''}),),
            (self.supplied('alpha', files={'alpha/extra.pth': b''}),),
            (self.supplied('alpha', files={'../extra.py': b''}),),
            (self.supplied('alpha', files={'ALPHA/dummy': b''}),),
            (self.supplied('alpha', files={'alpha/part': b'', 'alpha/part/child': b''}),),
            (self.supplied('alpha', files={'alpha/payload': b'x' * 65536}),),
            (self.supplied('alpha', files={'alpha-1.0.dist-info/Entry_Points.txt':
                                         b'[console_scripts]\napp = alpha:main\n'}),),
            (self.supplied('alpha', requirements=('beta',), files={'shared/item': b''}),
             self.supplied('beta', files={'shared/item': b''})),
        ):
            frame, receipts = self.frame(*supplied)
            with self.subTest(files=[pkg['sha256'] for pkg, _, _ in supplied]):
                with self.assertRaisesRegex(ProvisionError, 'NO_SUPPORTED_PACKAGE_SOLUTION'):
                    self.ingest(frame, receipts)
        self.assertFalse((self.store.root / 'packages').exists())

    def test_streams_deflate_to_eof_and_accepts_zip64_local_sizes(self):
        import random

        noise = random.Random(7).randbytes(8192)
        body = noise + b'x' * (65537 - len(noise))
        wheel = make_wheel('alpha', '1.0', files={'alpha/payload': body}, force_zip64=True)
        args = {
            'name': 'alpha', 'filename': 'alpha-1.0-py3-none-any.whl', 'target_version': '3.13.5',
            'protected': set(), 'charge': lambda _: None,
        }
        inspected = inspect_wheel(io.BytesIO(wheel), **args)
        self.assertGreater(inspected.unpacked_bytes, len(body))
        for invalid in (wheel[:-5], wheel + b'trailer'):
            with self.assertRaises(WheelIncompatible):
                inspect_wheel(io.BytesIO(invalid), **args)

    def test_cas_does_not_follow_symlink_in_object_or_directory(self):
        package, _, data = self.supplied('alpha')
        digest, size = package['sha256'], len(data)
        path = self.store.publish_package(digest, size, io.BytesIO(data))
        actual = path.with_name('untouched')
        path.rename(actual)
        path.symlink_to(actual)
        with self.assertRaises(TamperingError):
            self.store.verify_package(digest, size)
        with self.assertRaises(TamperingError):
            self.store.publish_package(digest, size, io.BytesIO(data))
        location = path.parent.with_name('retained')
        path.parent.rename(location)
        path.parent.symlink_to(location, target_is_directory=True)
        with self.assertRaises(TamperingError):
            self.store.verify_package(digest, size)
        self.assertEqual((location / actual.name).read_bytes(), data)

    def test_provision_partial_output_is_not_authoritative(self):
        alpha = self.supplied('alpha', requirements=('beta',))
        beta = self.supplied('beta')
        frame, receipts = self.frame(alpha, beta)
        ordered = sorted((alpha, beta), key=lambda item: item[0]['sha256'])
        publish = self.store.publish_package
        published = []

        def fail(digest, size, source):
            if published:
                raise TrustStoreError('PACKAGE_CAS_PUBLISH_FAILED')
            published.append(publish(digest, size, source))

        with patch.object(self.store, 'publish_package', side_effect=fail):
            with self.assertRaisesRegex(TrustStoreError, 'PACKAGE_CAS_PUBLISH_FAILED'):
                self.ingest(frame, receipts)
        self.assertEqual(len(published), 1)
        first, second = [item[0] for item in ordered]
        self.assertEqual(self.store.verify_package(first['sha256'], first['size_bytes']), published[0])
        with self.assertRaisesRegex(TrustStoreError, 'PACKAGE_CAS_MISSING'):
            self.store.verify_package(second['sha256'], second['size_bytes'])
        verified, blobs, used = self.ingest(frame, receipts)
        self.assertEqual(len(verified.packages), len(blobs))
        self.assertEqual(used, receipts)

    def test_cas_concurrency_and_tampering(self):
        package, _, data = self.supplied('alpha')
        digest, size = package['sha256'], len(data)
        barrier = threading.Barrier(4)

        def publish():
            barrier.wait(timeout=5)
            return self.store.publish_package(digest, size, io.BytesIO(data))

        with ThreadPoolExecutor(max_workers=4) as pool:
            results = [pool.submit(publish) for _ in range(4)]
            paths = {task.result(timeout=5) for task in results}
        self.assertEqual(len(paths), 1)
        path = self.store.verify_package(digest, size)
        self.assertEqual(path.stat().st_mode & 0o777, 0o444)
        self.assertEqual(path.stat().st_nlink, 1)
        self.assertEqual(path.read_bytes(), data)
        path.chmod(0o600)
        path.write_bytes(b'\0' * size)
        path.chmod(0o444)
        for action in (lambda: self.store.verify_package(digest, size),
                       lambda: self.store.publish_package(digest, size, io.BytesIO(data))):
            with self.assertRaises(TamperingError):
                action()
        self.assertEqual(path.read_bytes(), b'\0' * size)
