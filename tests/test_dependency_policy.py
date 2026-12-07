"""Testes unitários e adversariais da política determinística de dependências (Change 7 T1 / C7-01)."""
from __future__ import annotations

import copy
from dataclasses import replace
import hashlib
import json
from types import MappingProxyType
import unittest

from udh.dependencies.dependency_policy import (
    BUILTIN_DEPENDENCY_PROFILES,
    DependencyPolicyDecision,
    DependencyPolicyError,
    LockfilePackage,
    ManifestDependency,
    PinnedPackageRef,
    ScriptExceptionApproval,
    StackDependencyProfile,
    ValidatedLockfile,
    ValidatedManifest,
    evaluate_dependency_decision,
    get_builtin_dependency_profile,
    normalize_package_name,
    parse_requirements_text,
    parse_untrusted_manifest,
    parse_version_specifier,
    pep440_key,
    validate_lockfile,
    validate_registry_host,
    version_satisfies_specifier,
)
from udh.core.domain import CoreError

SHA_A = 'a' * 64
SHA_B = 'b' * 64
SHA_C = 'c' * 64
SHA_D = 'd' * 64
TS_UTC = '2026-12-04T15:00:00Z'


def _wheel_pkg(
    name: str = 'my-pkg',
    version: str = '1.2.3',
    *,
    filename: str | None = None,
    artifact_kind: str = 'wheel',
    registry: str = 'files.pythonhosted.org',
    sha256: str = SHA_A,
    size_bytes: int = 4096,
    requires_install_script: bool = False,
) -> dict:
    if filename is None:
        dist = name.replace('-', '_')
        filename = f'{dist}-{version}-py3-none-any.whl' if artifact_kind == 'wheel' else f'{dist}-{version}.tar.gz'
    return {
        'name': name,
        'version': version,
        'filename': filename,
        'artifact_kind': artifact_kind,
        'registry': registry,
        'sha256': sha256,
        'size_bytes': size_bytes,
        'requires_install_script': requires_install_script,
    }


def _lockfile_payload(profile: StackDependencyProfile, packages: list[dict]) -> dict:
    return {
        'schema_version': 1,
        'ecosystem': profile.ecosystem,
        'stack_profile': profile.stack_profile,
        'policy_sha256': profile.policy_sha256,
        'packages': packages,
    }


class TestBuiltinProfilesAndPrimitives(unittest.TestCase):
    def test_builtin_profiles_are_immutable_and_canonical(self) -> None:
        self.assertIsInstance(BUILTIN_DEPENDENCY_PROFILES, MappingProxyType)
        with self.assertRaises(TypeError):
            BUILTIN_DEPENDENCY_PROFILES['injected'] = None  # type: ignore[index]

        stdlib = get_builtin_dependency_profile('python3-stdlib-web-v1')
        wheels = get_builtin_dependency_profile('python3-wheels-web-v1')

        self.assertFalse(stdlib.allow_external_packages)
        self.assertEqual(stdlib.allowed_registries, ())
        self.assertEqual(stdlib.allowed_artifact_kinds, ('wheel',))
        self.assertEqual(stdlib.allowed_wheel_platforms, ('any',))
        self.assertEqual(stdlib.max_packages, 0)
        self.assertEqual(len(stdlib.policy_sha256), 64)

        self.assertTrue(wheels.allow_external_packages)
        self.assertEqual(wheels.allowed_registries, ('pypi.org', 'files.pythonhosted.org'))
        self.assertEqual(wheels.allowed_artifact_kinds, ('wheel',))
        self.assertEqual(wheels.allowed_wheel_platforms, ('any',))
        self.assertEqual(wheels.max_packages, 64)
        self.assertNotEqual(stdlib.policy_sha256, wheels.policy_sha256)

        with self.assertRaises(DependencyPolicyError) as ctx:
            get_builtin_dependency_profile('unknown-profile')
        self.assertEqual(ctx.exception.reason_code, 'UNKNOWN_STACK_PROFILE')
        self.assertIsInstance(ctx.exception, CoreError)
        self.assertIsInstance(ctx.exception, ValueError)
        self.assertIsInstance(ctx.exception.explanation, MappingProxyType)
        self.assertIs(ctx.exception.explanation['allows_bypass'], False)

    def test_normalize_package_name_pep503_and_rejections(self) -> None:
        self.assertEqual(normalize_package_name('My_Pkg.Name--v2'), 'my-pkg-name-v2')
        self.assertEqual(normalize_package_name('a'), 'a')
        self.assertEqual(normalize_package_name('jmespath'), 'jmespath')
        self.assertEqual(normalize_package_name('my.github-client'), 'my-github-client')

        class SubStr(str):
            pass

        for bad in (
            '',
            ' ',
            '-leading',
            'trailing-',
            'a..b',
            'pkg/sub',
            'pkg\n',
            'a' * 129,
            123,
            SubStr('valid-pkg'),
        ):
            with self.assertRaises(DependencyPolicyError):
                normalize_package_name(bad)

    def test_validate_registry_host_blocks_private_reserved_and_ip_tricks(self) -> None:
        self.assertEqual(validate_registry_host('pypi.org'), 'pypi.org')
        self.assertEqual(validate_registry_host('files.pythonhosted.org'), 'files.pythonhosted.org')

        for bad in (
            'PyPI.org',
            'pypi.org\n',
            'https://pypi.org',
            'pypi.org:443',
            'pypi.org/simple',
            'user:pass@pypi.org',
            'localhost',
            'evil.localhost',
            'a.b.localhost',
            'registry.local',
            'registry.internal',
            'registry.localdomain',
            'registry.home.arpa',
            '1.0.0.127.in-addr.arpa',
            'evil.invalid',
            'evil.test',
            'evil.example',
            '127.0.0.1',
            '127.1',
            '0177.0.0.1',
            '0x7f.0.0.1',
            '::1',
            '[::1]',
            'a.' * 127 + 'com',
            'singlelabel',
            'bad_under.org',
        ):
            with self.assertRaises(DependencyPolicyError) as ctx:
                validate_registry_host(bad)
            self.assertEqual(ctx.exception.reason_code, 'INVALID_REGISTRY_HOST')

    def test_pep440_composite_ordering_and_compatible_release(self) -> None:
        ordered = [
            '0.1',
            '1.0.dev0',
            '1.0a0.dev0',
            '1.0a0',
            '1.0a0.post0.dev0',
            '1.0a0.post0',
            '1.0b0',
            '1.0rc0',
            '1.0',
            '1.0.post0.dev0',
            '1.0.post0',
            '1.0.1',
            '1.2',
            '1.2.3',
            '2.0.dev0',
            '2.0a0',
            '2.0',
        ]
        keys = [pep440_key(v) for v in ordered]
        self.assertEqual(keys, sorted(keys))
        self.assertEqual(len(set(keys)), len(keys))
        self.assertEqual(pep440_key('1.0'), pep440_key('1.0.0'))

        # Direct comparison semantics on pep440_key for < and >
        self.assertTrue(version_satisfies_specifier('2.0a0', '<2.0'))
        self.assertTrue(version_satisfies_specifier('1.0.post0', '>1.0'))
        self.assertTrue(version_satisfies_specifier('1.0.0', '==1.0'))
        self.assertFalse(version_satisfies_specifier('1.0.0', '!=1.0'))

        # Exact PEP 440 ~= upper bound prefix rule
        self.assertTrue(version_satisfies_specifier('1.2', '~=1.2'))
        self.assertTrue(version_satisfies_specifier('1.9.9', '~=1.2'))
        self.assertFalse(version_satisfies_specifier('2.0a0', '~=1.2'))
        self.assertFalse(version_satisfies_specifier('2.0.dev0', '~=1.2'))
        self.assertFalse(version_satisfies_specifier('1.1.9', '~=1.2'))

        self.assertTrue(version_satisfies_specifier('1.2.3', '~=1.2.3'))
        self.assertTrue(version_satisfies_specifier('1.2.9', '~=1.2.3'))
        self.assertFalse(version_satisfies_specifier('1.3a0', '~=1.2.3'))
        self.assertFalse(version_satisfies_specifier('1.3.0.dev0', '~=1.2.3'))
        self.assertTrue(version_satisfies_specifier('1', '~=1.0.0'))

        for bad_spec in ('~=1', '==1.0+local', '==1!1.0', '==v1.0', '==01.0', '==1.0.*', '>=1.0,<=2.0,!=1.1,!=1.2,!=1.3', '==1.0\n'):
            with self.assertRaises(DependencyPolicyError):
                parse_version_specifier(bad_spec)

        # Max valid 4-clause specifier length (4 * (2 + 64) + 3 = 267 chars) must pass consistently
        v64 = '1.' + ('1' * 62)
        self.assertEqual(len(v64), 64)
        spec_267 = f'>={v64},<={v64},=={v64},~={v64}'
        self.assertEqual(len(spec_267), 267)
        self.assertEqual(len(parse_version_specifier(spec_267)), 4)
        self.assertTrue(version_satisfies_specifier(v64, spec_267))
        wheels = get_builtin_dependency_profile('python3-wheels-web-v1')
        parsed_req_267 = parse_requirements_text(f'longpkg{spec_267}', profile=wheels)
        self.assertEqual(parsed_req_267.dependencies[0].specifier, spec_267)

    def test_pinned_ref_and_script_exception_fail_closed_validation(self) -> None:
        ref = PinnedPackageRef(name='my-pkg', version='1.0.0', sha256=SHA_A)
        self.assertEqual(ref.name, 'my-pkg')

        # Non-canonical name rejected fail-closed (not silently rewritten)
        with self.assertRaises(DependencyPolicyError):
            PinnedPackageRef(name='My_Pkg', version='1.0.0', sha256=SHA_A)

        class SubStr(str):
            pass

        with self.assertRaises(DependencyPolicyError):
            PinnedPackageRef(name='my-pkg', version='1.0.0', sha256=SubStr(SHA_A))

        # ScriptExceptionApproval rejects surrogate U+D800, Zl/Zp, bad actor_route, non-str timestamp
        for bad_reason in ('', '   ', 'ok\ud800bad', 'line\u2028break', 'para\u2029break', 'bidi\u202etest', 'ctrl\x07', 'a' * 513):
            with self.assertRaises(DependencyPolicyError):
                ScriptExceptionApproval(
                    name='my-pkg',
                    version='1.0.0',
                    sha256=SHA_A,
                    source='advanced_user_decision',
                    actor_route='OPERATOR_LOCAL',
                    reason=bad_reason,
                    approved_at=TS_UTC,
                )

        with self.assertRaises(DependencyPolicyError):
            ScriptExceptionApproval(
                name='my-pkg',
                version='1.0.0',
                sha256=SHA_A,
                source='advanced_user_decision',
                actor_route='AGENT',
                reason='Audited exception.',
                approved_at=TS_UTC,
            )

        with self.assertRaises(DependencyPolicyError):
            ScriptExceptionApproval(
                name='my-pkg',
                version='1.0.0',
                sha256=SHA_A,
                source='advanced_user_decision',
                actor_route='OPERATOR_LOCAL',
                reason='Audited exception.',
                approved_at=SubStr(TS_UTC),
            )

        with self.assertRaises(DependencyPolicyError):
            StackDependencyProfile(
                stack_profile='bad-plat',
                ecosystem='python-wheel-v1',
                allow_external_packages=True,
                allowed_registries=('pypi.org',),
                allowed_artifact_kinds=('wheel',),
                allowed_wheel_platforms=('manylinux_2_17_x86_64',),
                preinstalled_packages=(),
                script_exceptions=(),
                max_packages=8,
                max_package_bytes=1024,
                max_total_bytes=4096,
            )

        # StackDependencyProfile.__post_init__ invariants (including SubStr in allowed_wheel_platforms)
        adv_exc = ScriptExceptionApproval(
            name='pkg-a',
            version='1.0.0',
            sha256=SHA_A,
            source='advanced_user_decision',
            actor_route='OPERATOR_LOCAL',
            reason='Não permitido como exceção do perfil.',
            approved_at=TS_UTC,
        )
        prof_exc = ScriptExceptionApproval(
            name='pkg-a',
            version='1.0.0',
            sha256=SHA_A,
            source='stack_profile',
            actor_route='STACK_PROFILE_RELEASE',
            reason='Exceção do perfil.',
            approved_at=TS_UTC,
        )
        invalid_profile_kwargs_list = [
            dict(allowed_wheel_platforms=(SubStr('any'),)),
            dict(allowed_registries=('pypi.org', 'pypi.org')),
            dict(allow_external_packages=False, allowed_registries=('pypi.org',), max_packages=0),
            dict(allow_external_packages=False, allowed_registries=(), max_packages=1),
            dict(max_package_bytes=8192, max_total_bytes=4096),
            dict(script_exceptions=(adv_exc,)),
            dict(script_exceptions=(prof_exc, prof_exc)),
            dict(preinstalled_packages=(PinnedPackageRef('dup', '1.0.0', SHA_A), PinnedPackageRef('dup', '2.0.0', SHA_B))),
        ]
        base_kwargs = dict(
            stack_profile='valid-prof',
            ecosystem='python-wheel-v1',
            allow_external_packages=True,
            allowed_registries=('pypi.org',),
            allowed_artifact_kinds=('wheel',),
            allowed_wheel_platforms=('any',),
            preinstalled_packages=(),
            script_exceptions=(),
            max_packages=8,
            max_package_bytes=1024,
            max_total_bytes=4096,
        )
        for overrides in invalid_profile_kwargs_list:
            with self.subTest(overrides=overrides):
                kwargs = {**base_kwargs, **overrides}
                with self.assertRaises(DependencyPolicyError) as ctx:
                    StackDependencyProfile(**kwargs)  # type: ignore[arg-type]
                self.assertEqual(ctx.exception.reason_code, 'INVALID_STACK_PROFILE')


class TestManifestParsing(unittest.TestCase):
    def setUp(self) -> None:
        self.stdlib = get_builtin_dependency_profile('python3-stdlib-web-v1')
        self.wheels = get_builtin_dependency_profile('python3-wheels-web-v1')

    def test_parse_requirements_text_accepts_legitimate_edge_names_and_spaces(self) -> None:
        raw = (
            '# full-line comment\n'
            '\n'
            'jmespath==1.0.1  \r\n'
            'jsonpath==0.82\n'
            'path == 16.0.0\n'
            'my.github-client==1.0.0\n'
            'my.git == 1.0.0\n'
            'other.git  == 1.0.0\n'
            'tab.git\t == 1.0.0\n'
            'requests >= 2.0, < 3.0\n'
        )
        manifest = parse_requirements_text(raw, profile=self.wheels)
        self.assertIsInstance(manifest, ValidatedManifest)
        self.assertEqual(
            [(d.name, d.specifier) for d in manifest.dependencies],
            [
                ('jmespath', '==1.0.1'),
                ('jsonpath', '==0.82'),
                ('my-git', '==1.0.0'),
                ('my-github-client', '==1.0.0'),
                ('other-git', '==1.0.0'),
                ('path', '==16.0.0'),
                ('requests', '>=2.0,<3.0'),
                ('tab-git', '==1.0.0'),
            ],
        )
        # Round-trip via to_payload_dict() -> parse_untrusted_manifest()
        reloaded = parse_untrusted_manifest(manifest.to_payload_dict(), profile=self.wheels)
        self.assertEqual(reloaded, manifest)
        # to_dict() includes manifest_sha256 and is rejected as raw input
        audit_dict = manifest.to_dict()
        self.assertEqual(audit_dict['manifest_sha256'], manifest.manifest_sha256)
        with self.assertRaises(DependencyPolicyError) as ctx:
            parse_untrusted_manifest(audit_dict, profile=self.wheels)
        self.assertEqual(ctx.exception.reason_code, 'INVALID_MANIFEST_SCHEMA')

    def test_parse_requirements_text_deterministic_rejections(self) -> None:
        cases = [
            ('requests==2.32.3 \\', 'MANIFEST_LINE_CONTINUATION_FORBIDDEN'),
            ('# comment \\\nevil==1.0.0', 'MANIFEST_LINE_CONTINUATION_FORBIDDEN'),
            ('-e ./local-pkg', 'DEPENDENCY_LOCAL_PATH_FORBIDDEN'),
            ('--editable=./local-pkg', 'DEPENDENCY_LOCAL_PATH_FORBIDDEN'),
            ('-e git+https://github.com/org/repo.git', 'DEPENDENCY_VCS_FORBIDDEN'),
            ('--editable GIT+https://github.com/org/repo.git', 'DEPENDENCY_VCS_FORBIDDEN'),
            ('--index-url https://evil.example/simple', 'MANIFEST_OPTION_FORBIDDEN'),
            ('-r ./other.txt', 'MANIFEST_OPTION_FORBIDDEN'),
            ('--trusted-host evil.org', 'MANIFEST_OPTION_FORBIDDEN'),
            ('git+https://github.com/org/repo.git', 'DEPENDENCY_VCS_FORBIDDEN'),
            ('GIT+https://github.com/org/repo.git#egg=foo', 'DEPENDENCY_VCS_FORBIDDEN'),
            ('https://github.com/org/repo.git', 'DEPENDENCY_VCS_FORBIDDEN'),
            ('pkg @ https://evil.org/pkg-1.0-py3-none-any.whl', 'DEPENDENCY_URL_FORBIDDEN'),
            ('https://evil.org/pkg-1.0.whl', 'DEPENDENCY_URL_FORBIDDEN'),
            ('file:///etc/passwd', 'DEPENDENCY_URL_FORBIDDEN'),
            ('FILE:/tmp/pkg.whl', 'DEPENDENCY_URL_FORBIDDEN'),
            ('.', 'DEPENDENCY_LOCAL_PATH_FORBIDDEN'),
            ('./local_pkg', 'DEPENDENCY_LOCAL_PATH_FORBIDDEN'),
            ('../pkg', 'DEPENDENCY_LOCAL_PATH_FORBIDDEN'),
            ('/tmp/pkg.whl', 'DEPENDENCY_LOCAL_PATH_FORBIDDEN'),
            ('C:pkg.whl', 'DEPENDENCY_LOCAL_PATH_FORBIDDEN'),
            ('pkg.WHL', 'DEPENDENCY_LOCAL_PATH_FORBIDDEN'),
            ('PATH=./local', 'DEPENDENCY_LOCAL_PATH_FORBIDDEN'),
            ('requests[security]==2.32.3', 'INVALID_MANIFEST_ENTRY'),
            ('requests==2.32.3; python_version >= "3.10"', 'INVALID_MANIFEST_ENTRY'),
            ('requests==2.32.3 # inline comment', 'INVALID_MANIFEST_ENTRY'),
            ('requests', 'INVALID_MANIFEST_ENTRY'),
            ('requests==2.32.3\x00', 'INVALID_MANIFEST_ENTRY'),
            ('requests==2.32.3\rfoo==1.0', 'INVALID_MANIFEST_ENTRY'),
            ('# ok\u2028evil==1.0.0', 'INVALID_MANIFEST_ENTRY'),
            ('# ok\u2029evil==1.0.0', 'INVALID_MANIFEST_ENTRY'),
            ('requests==2.32.3\ud800', 'INVALID_MANIFEST_ENTRY'),
            ('requests==2.32.3\u202e', 'INVALID_MANIFEST_ENTRY'),
            ('requests==2.32.3\x0b', 'INVALID_MANIFEST_ENTRY'),
        ]
        for line, expected_code in cases:
            with self.subTest(line=repr(line)):
                with self.assertRaises(DependencyPolicyError) as ctx:
                    parse_requirements_text(line, profile=self.wheels)
                self.assertEqual(ctx.exception.reason_code, expected_code)

        # Non-str and size/line limits
        with self.assertRaises(DependencyPolicyError) as ctx:
            parse_requirements_text(b'requests==1.0.0', profile=self.wheels)  # type: ignore[arg-type]
        self.assertEqual(ctx.exception.reason_code, 'INVALID_MANIFEST_ENTRY')

        with self.assertRaises(DependencyPolicyError) as ctx:
            parse_requirements_text('a==1.0\n' * 1025, profile=self.wheels)
        self.assertEqual(ctx.exception.reason_code, 'MANIFEST_LIMIT_EXCEEDED')

        with self.assertRaises(DependencyPolicyError) as ctx:
            parse_requirements_text('#' + ('x' * 65536), profile=self.wheels)
        self.assertEqual(ctx.exception.reason_code, 'MANIFEST_LIMIT_EXCEEDED')

        # Isolated CR must be rejected with INVALID_MANIFEST_ENTRY even when payload > 65536 bytes
        with self.assertRaises(DependencyPolicyError) as ctx:
            parse_requirements_text(('a' * 70000) + '\r', profile=self.wheels)
        self.assertEqual(ctx.exception.reason_code, 'INVALID_MANIFEST_ENTRY')

    def test_stdlib_profile_rejects_external_manifest_without_shadowing(self) -> None:
        with self.assertRaises(DependencyPolicyError) as ctx:
            parse_requirements_text('requests==2.32.3', profile=self.stdlib)
        self.assertEqual(ctx.exception.reason_code, 'EXTERNAL_PACKAGES_NOT_ALLOWED_IN_PROFILE')

        # Empty manifest is allowed in stdlib profile
        empty = parse_requirements_text('# stdlib only\n', profile=self.stdlib)
        self.assertEqual(empty.dependencies, ())

        # Preinstalled package satisfied by specifier in allow_external_packages=False profile
        custom = StackDependencyProfile(
            stack_profile='python3-stdlib-plus-pre',
            ecosystem='python-wheel-v1',
            allow_external_packages=False,
            allowed_registries=(),
            allowed_artifact_kinds=('wheel',),
            allowed_wheel_platforms=('any',),
            preinstalled_packages=(PinnedPackageRef('pre-lib', '1.5.0', SHA_A),),
            script_exceptions=(),
            max_packages=0,
            max_package_bytes=33554432,
            max_total_bytes=134217728,
        )
        ok = parse_requirements_text('Pre_Lib>=1.0,<2.0', profile=custom)
        self.assertEqual(ok.dependencies, (ManifestDependency('pre-lib', '>=1.0,<2.0'),))

        with self.assertRaises(DependencyPolicyError) as ctx:
            parse_requirements_text('pre-lib>=2.0', profile=custom)
        self.assertEqual(ctx.exception.reason_code, 'EXTERNAL_PACKAGES_NOT_ALLOWED_IN_PROFILE')

    def test_parse_untrusted_manifest_rejects_duplicates_and_extra_fields(self) -> None:
        raw = {
            'schema_version': 1,
            'ecosystem': 'python-wheel-v1',
            'stack_profile': self.wheels.stack_profile,
            'dependencies': [
                {'name': 'My_Pkg', 'specifier': '==1.0.0'},
                {'name': 'my-pkg', 'specifier': '==1.0.0'},
            ],
        }
        snapshot = copy.deepcopy(raw)
        with self.assertRaises(DependencyPolicyError) as ctx:
            parse_untrusted_manifest(raw, profile=self.wheels)
        self.assertEqual(ctx.exception.reason_code, 'DUPLICATE_PACKAGE_NAME')
        self.assertEqual(raw, snapshot)

        raw_extra = {
            'schema_version': 1,
            'ecosystem': 'python-wheel-v1',
            'stack_profile': self.wheels.stack_profile,
            'approved': True,
            'dependencies': [],
        }
        with self.assertRaises(DependencyPolicyError) as ctx:
            parse_untrusted_manifest(raw_extra, profile=self.wheels)
        self.assertEqual(ctx.exception.reason_code, 'INVALID_MANIFEST_SCHEMA')

        # Anti-DoS cap (> 256 entries) triggers PACKAGE_LIMIT_EXCEEDED
        huge = {
            'schema_version': 1,
            'ecosystem': 'python-wheel-v1',
            'stack_profile': self.wheels.stack_profile,
            'dependencies': [{'name': f'pkg-{i}', 'specifier': '==1.0.0'} for i in range(257)],
        }
        with self.assertRaises(DependencyPolicyError) as ctx:
            parse_untrusted_manifest(huge, profile=self.wheels)
        self.assertEqual(ctx.exception.reason_code, 'PACKAGE_LIMIT_EXCEEDED')


class TestLockfileValidation(unittest.TestCase):
    def setUp(self) -> None:
        self.stdlib = get_builtin_dependency_profile('python3-stdlib-web-v1')
        self.wheels = get_builtin_dependency_profile('python3-wheels-web-v1')

    def test_validate_lockfile_deterministic_and_round_trip(self) -> None:
        payload = _lockfile_payload(
            self.wheels,
            [
                _wheel_pkg('Zeta_Pkg', '2.0.0', sha256=SHA_B),
                _wheel_pkg('Alpha.Pkg', '1.0.0', sha256=SHA_A, filename='alpha_pkg-1.0.0-1-py2.py3-none-any.whl'),
            ],
        )
        snapshot = copy.deepcopy(payload)
        validated = validate_lockfile(payload, profile=self.wheels)
        self.assertEqual(payload, snapshot)
        self.assertIsInstance(validated, ValidatedLockfile)
        self.assertEqual([p.name for p in validated.packages], ['alpha-pkg', 'zeta-pkg'])

        # Accepts ValidatedLockfile directly and produces identical hash
        revalidated = validate_lockfile(validated, profile=self.wheels)
        self.assertEqual(revalidated, validated)
        # Re-validating against a different profile fails closed
        with self.assertRaises(DependencyPolicyError) as ctx:
            validate_lockfile(validated, profile=self.stdlib)
        self.assertEqual(ctx.exception.reason_code, 'INVALID_LOCKFILE_SCHEMA')

    def test_malformed_validated_lockfile_has_structured_error(self) -> None:
        validated = validate_lockfile(
            _lockfile_payload(self.wheels, [_wheel_pkg()]), profile=self.wheels
        )
        for packages in (None, [validated.packages[0]], (None,)):
            with self.subTest(packages=packages):
                malformed = replace(validated, packages=packages)  # type: ignore[arg-type]
                with self.assertRaises(DependencyPolicyError) as ctx:
                    validate_lockfile(malformed, profile=self.wheels)
                self.assertEqual(ctx.exception.reason_code, 'INVALID_LOCKFILE_SCHEMA')
                self.assertIs(ctx.exception.explanation['allows_bypass'], False)

        bad_package = replace(validated.packages[0], sha256='inválido')
        with self.assertRaises(DependencyPolicyError) as ctx:
            validate_lockfile(replace(validated, packages=(bad_package,)), profile=self.wheels)
        self.assertEqual(ctx.exception.reason_code, 'MISSING_OR_INVALID_HASH')

        too_many = replace(validated, packages=validated.packages * 257)
        with self.assertRaises(DependencyPolicyError) as ctx:
            validate_lockfile(too_many, profile=self.wheels)
        self.assertEqual(ctx.exception.reason_code, 'PACKAGE_LIMIT_EXCEEDED')
        with self.assertRaises(DependencyPolicyError) as ctx:
            validate_lockfile(replace(too_many, schema_version=2), profile=self.wheels)
        self.assertEqual(ctx.exception.reason_code, 'INVALID_LOCKFILE_SCHEMA')

    def test_lockfile_checks_all_package_fields_before_profile_membership(self) -> None:
        bad_registry = _wheel_pkg('alpha', registry='other.org')
        missing_hash = _wheel_pkg('beta')
        del missing_hash['sha256']
        for packages in ([bad_registry, missing_hash], [missing_hash, bad_registry]):
            with self.subTest(packages=packages):
                with self.assertRaises(DependencyPolicyError) as ctx:
                    validate_lockfile(_lockfile_payload(self.wheels, packages), profile=self.wheels)
                self.assertEqual(ctx.exception.reason_code, 'MISSING_OR_INVALID_HASH')

    def test_disabled_external_packages_take_precedence_over_registry_type(self) -> None:
        package = _wheel_pkg('alpha', '1.0', sha256=SHA_A)
        package['registry'] = None
        with self.assertRaises(DependencyPolicyError) as ctx:
            validate_lockfile(_lockfile_payload(self.stdlib, [package]), profile=self.stdlib)
        self.assertEqual(ctx.exception.reason_code, 'EXTERNAL_PACKAGES_NOT_ALLOWED_IN_PROFILE')

        stdlib_with_package = replace(
            self.stdlib, preinstalled_packages=(PinnedPackageRef('alpha', '1.0', SHA_A),)
        )
        for profile in (self.wheels, stdlib_with_package):
            with self.subTest(profile=profile.stack_profile):
                with self.assertRaises(DependencyPolicyError) as ctx:
                    validate_lockfile(_lockfile_payload(profile, [package]), profile=profile)
                self.assertEqual(ctx.exception.reason_code, 'REGISTRY_NOT_ALLOWED')

    def test_validate_lockfile_no_shadowing_for_missing_hash_and_stdlib_profile(self) -> None:
        # Missing sha256 key must raise MISSING_OR_INVALID_HASH even when other keys are also missing
        pkg_no_hash = _wheel_pkg('alpha', '1.0.0')
        del pkg_no_hash['sha256']
        del pkg_no_hash['size_bytes']
        with self.assertRaises(DependencyPolicyError) as ctx:
            validate_lockfile(_lockfile_payload(self.wheels, [pkg_no_hash]), profile=self.wheels)
        self.assertEqual(ctx.exception.reason_code, 'MISSING_OR_INVALID_HASH')

        # None and uppercase sha256 raise MISSING_OR_INVALID_HASH
        for bad_hash in (None, 'A' * 64, 'not-a-hash'):
            with self.assertRaises(DependencyPolicyError) as ctx:
                validate_lockfile(
                    _lockfile_payload(self.wheels, [_wheel_pkg('alpha', '1.0.0', sha256=bad_hash)]),  # type: ignore[arg-type]
                    profile=self.wheels,
                )
            self.assertEqual(ctx.exception.reason_code, 'MISSING_OR_INVALID_HASH')

        # Step 4 (total_bytes) must run AFTER steps 2 & 3 on all entries (no shadowing of later hash errors)
        tight_bytes_profile = StackDependencyProfile(
            stack_profile='python3-tight-bytes',
            ecosystem='python-wheel-v1',
            allow_external_packages=True,
            allowed_registries=('files.pythonhosted.org',),
            allowed_artifact_kinds=('wheel',),
            allowed_wheel_platforms=('any',),
            preinstalled_packages=(),
            script_exceptions=(),
            max_packages=8,
            max_package_bytes=100,
            max_total_bytes=150,
        )
        missing_later = _wheel_pkg('gamma', '1.0.0', size_bytes=10)
        del missing_later['sha256']
        with self.assertRaises(DependencyPolicyError) as ctx:
            validate_lockfile(
                _lockfile_payload(
                    tight_bytes_profile,
                    [
                        _wheel_pkg('alpha', '1.0.0', sha256=SHA_A, size_bytes=100),
                        _wheel_pkg('beta', '1.0.0', sha256=SHA_B, size_bytes=100),
                        missing_later,
                    ],
                ),
                profile=tight_bytes_profile,
            )
        self.assertEqual(ctx.exception.reason_code, 'MISSING_OR_INVALID_HASH')

        # External package in stdlib profile must raise EXTERNAL_PACKAGES_NOT_ALLOWED_IN_PROFILE
        with self.assertRaises(DependencyPolicyError) as ctx:
            validate_lockfile(_lockfile_payload(self.stdlib, [_wheel_pkg('alpha', '1.0.0')]), profile=self.stdlib)
        self.assertEqual(ctx.exception.reason_code, 'EXTERNAL_PACKAGES_NOT_ALLOWED_IN_PROFILE')

        # Registry not in allowlist
        with self.assertRaises(DependencyPolicyError) as ctx:
            validate_lockfile(
                _lockfile_payload(self.wheels, [_wheel_pkg('alpha', '1.0.0', registry='evil.org')]),
                profile=self.wheels,
            )
        self.assertEqual(ctx.exception.reason_code, 'REGISTRY_NOT_ALLOWED')

        # Fake stack-profile registry when package is NOT preinstalled
        with self.assertRaises(DependencyPolicyError) as ctx:
            validate_lockfile(
                _lockfile_payload(self.wheels, [_wheel_pkg('alpha', '1.0.0', registry='stack-profile')]),
                profile=self.wheels,
            )
        self.assertEqual(ctx.exception.reason_code, 'REGISTRY_NOT_ALLOWED')

    def test_validate_lockfile_rejects_schema_abuses_and_filename_spoofing(self) -> None:
        # Bool schema_version (True == 1) rejected
        bad_ver = _lockfile_payload(self.wheels, [])
        bad_ver['schema_version'] = True
        with self.assertRaises(DependencyPolicyError) as ctx:
            validate_lockfile(bad_ver, profile=self.wheels)
        self.assertEqual(ctx.exception.reason_code, 'INVALID_LOCKFILE_SCHEMA')

        # Extra auto-approval field rejected
        extra = _lockfile_payload(self.wheels, [])
        extra['approved'] = True
        with self.assertRaises(DependencyPolicyError) as ctx:
            validate_lockfile(extra, profile=self.wheels)
        self.assertEqual(ctx.exception.reason_code, 'INVALID_LOCKFILE_SCHEMA')

        # sdist claiming requires_install_script=False rejected
        with self.assertRaises(DependencyPolicyError) as ctx:
            validate_lockfile(
                _lockfile_payload(
                    self.wheels,
                    [_wheel_pkg('alpha', '1.0.0', artifact_kind='sdist', requires_install_script=False)],
                ),
                profile=self.wheels,
            )
        self.assertEqual(ctx.exception.reason_code, 'LOCKFILE_CONTRACT_INCONSISTENT')

        # sdist filename mismatched with package name/version rejected
        with self.assertRaises(DependencyPolicyError) as ctx:
            validate_lockfile(
                _lockfile_payload(
                    self.wheels,
                    [_wheel_pkg('requests', '2.32.3', filename='evil-9.9.9.tar.gz', artifact_kind='sdist', requires_install_script=True)],
                ),
                profile=self.wheels,
            )
        self.assertEqual(ctx.exception.reason_code, 'INVALID_LOCKFILE_SCHEMA')

        # sdist with hyphenated name splits cleanly on last '-' (both .tar.gz and .zip)
        for sdist_file in ('my-cool-pkg-1.2.3.tar.gz', 'my-cool-pkg-1.2.3.zip'):
            sdist_ok = validate_lockfile(
                _lockfile_payload(
                    self.wheels,
                    [_wheel_pkg('my-cool-pkg', '1.2.3', filename=sdist_file, artifact_kind='sdist', requires_install_script=True)],
                ),
                profile=self.wheels,
            )
            self.assertEqual(sdist_ok.packages[0].artifact_kind, 'sdist')

        # Wheel dist > 128 chars inside <= 200-char filename must raise INVALID_LOCKFILE_SCHEMA (not INVALID_PACKAGE_NAME)
        with self.assertRaises(DependencyPolicyError) as ctx:
            validate_lockfile(
                _lockfile_payload(
                    self.wheels,
                    [_wheel_pkg('a', '1.0.0', filename=('a' * 130) + '-1.0.0-py3-none-any.whl')],
                ),
                profile=self.wheels,
            )
        self.assertEqual(ctx.exception.reason_code, 'INVALID_LOCKFILE_SCHEMA')

        # Duplicate filename across distinct package names -> DUPLICATE_PACKAGE_FILENAME
        with self.assertRaises(DependencyPolicyError) as ctx:
            validate_lockfile(
                _lockfile_payload(
                    self.wheels,
                    [
                        _wheel_pkg('alpha', '1.0.0', filename='alpha-1.0.0-py3-none-any.whl', sha256=SHA_A),
                        _wheel_pkg('beta', '1.0.0', filename='alpha-1.0.0-py3-none-any.whl', sha256=SHA_B),
                    ],
                ),
                profile=self.wheels,
            )
        self.assertEqual(ctx.exception.reason_code, 'DUPLICATE_PACKAGE_FILENAME')

        # Wheel invalid build tag (must start with digit)
        with self.assertRaises(DependencyPolicyError) as ctx:
            validate_lockfile(
                _lockfile_payload(
                    self.wheels,
                    [_wheel_pkg('alpha', '1.0.0', filename='alpha-1.0.0-abc-py3-none-any.whl')],
                ),
                profile=self.wheels,
            )
        self.assertEqual(ctx.exception.reason_code, 'INVALID_LOCKFILE_SCHEMA')

        # size_bytes type/non-positive -> INVALID_LOCKFILE_SCHEMA vs > max_package_bytes -> PACKAGE_SIZE_LIMIT_EXCEEDED
        for bad_size in (0, -5, True, '4096'):
            with self.assertRaises(DependencyPolicyError) as ctx:
                validate_lockfile(
                    _lockfile_payload(self.wheels, [_wheel_pkg('alpha', '1.0.0', size_bytes=bad_size)]),  # type: ignore[arg-type]
                    profile=self.wheels,
                )
            self.assertEqual(ctx.exception.reason_code, 'INVALID_LOCKFILE_SCHEMA')

        with self.assertRaises(DependencyPolicyError) as ctx:
            validate_lockfile(
                _lockfile_payload(self.wheels, [_wheel_pkg('alpha', '1.0.0', size_bytes=self.wheels.max_package_bytes + 1)]),
                profile=self.wheels,
            )
        self.assertEqual(ctx.exception.reason_code, 'PACKAGE_SIZE_LIMIT_EXCEEDED')

        # Total size_bytes across packages exceeding max_total_bytes -> PACKAGE_SIZE_LIMIT_EXCEEDED
        five_large = [
            _wheel_pkg(f'big-{i}', '1.0.0', sha256=f'{i:064x}', size_bytes=self.wheels.max_package_bytes)
            for i in range(5)
        ]
        with self.assertRaises(DependencyPolicyError) as ctx:
            validate_lockfile(_lockfile_payload(self.wheels, five_large), profile=self.wheels)
        self.assertEqual(ctx.exception.reason_code, 'PACKAGE_SIZE_LIMIT_EXCEEDED')

        # Duplicate normalized name in lockfile -> DUPLICATE_PACKAGE_NAME
        with self.assertRaises(DependencyPolicyError) as ctx:
            validate_lockfile(
                _lockfile_payload(
                    self.wheels,
                    [
                        _wheel_pkg('Alpha_Pkg', '1.0.0', sha256=SHA_A),
                        _wheel_pkg('alpha-pkg', '1.0.0', sha256=SHA_B),
                    ],
                ),
                profile=self.wheels,
            )
        self.assertEqual(ctx.exception.reason_code, 'DUPLICATE_PACKAGE_NAME')

        # to_dict() includes lockfile_sha256 (rejected as raw payload), to_payload_dict() reloads cleanly
        valid_lf = validate_lockfile(_lockfile_payload(self.wheels, [_wheel_pkg('alpha', '1.0.0')]), profile=self.wheels)
        self.assertEqual(validate_lockfile(valid_lf.to_payload_dict(), profile=self.wheels), valid_lf)
        with self.assertRaises(DependencyPolicyError) as ctx:
            validate_lockfile(valid_lf.to_dict(), profile=self.wheels)
        self.assertEqual(ctx.exception.reason_code, 'INVALID_LOCKFILE_SCHEMA')

        # Anti-DoS cap (> 256 entries) in validate_lockfile
        too_many = [_wheel_pkg(f'p-{i}', '1.0.0', sha256=f'{i:064x}') for i in range(257)]
        with self.assertRaises(DependencyPolicyError) as ctx:
            validate_lockfile(_lockfile_payload(self.wheels, too_many), profile=self.wheels)
        self.assertEqual(ctx.exception.reason_code, 'PACKAGE_LIMIT_EXCEEDED')

    def test_external_count_cannot_exceed_max_packages_via_preinstalled_slack(self) -> None:
        profile = StackDependencyProfile(
            stack_profile='python3-tight-limit',
            ecosystem='python-wheel-v1',
            allow_external_packages=True,
            allowed_registries=('files.pythonhosted.org',),
            allowed_artifact_kinds=('wheel',),
            allowed_wheel_platforms=('any',),
            preinstalled_packages=(
                PinnedPackageRef('pre-a', '1.0.0', SHA_A),
                PinnedPackageRef('pre-b', '1.0.0', SHA_B),
                PinnedPackageRef('pre-c', '1.0.0', SHA_C),
            ),
            script_exceptions=(),
            max_packages=1,
            max_package_bytes=1024 * 1024,
            max_total_bytes=4 * 1024 * 1024,
        )
        # 1 external + 2 preinstalled -> allowed
        ok = validate_lockfile(
            _lockfile_payload(
                profile,
                [
                    _wheel_pkg('pre-a', '1.0.0', registry='stack-profile', sha256=SHA_A),
                    _wheel_pkg('pre-b', '1.0.0', registry='stack-profile', sha256=SHA_B),
                    _wheel_pkg('ext-1', '1.0.0', sha256=SHA_D),
                ],
            ),
            profile=profile,
        )
        self.assertEqual(len(ok.packages), 3)

        # 2 external (even with 0 preinstalled, total 2 <= 1+3) -> must fail PACKAGE_LIMIT_EXCEEDED
        with self.assertRaises(DependencyPolicyError) as ctx:
            validate_lockfile(
                _lockfile_payload(
                    profile,
                    [
                        _wheel_pkg('ext-1', '1.0.0', sha256=SHA_A),
                        _wheel_pkg('ext-2', '1.0.0', sha256=SHA_B),
                    ],
                ),
                profile=profile,
            )
        self.assertEqual(ctx.exception.reason_code, 'PACKAGE_LIMIT_EXCEEDED')


class TestDependencyPolicyDecision(unittest.TestCase):
    def setUp(self) -> None:
        self.wheels = get_builtin_dependency_profile('python3-wheels-web-v1')

    def test_fast_mode_elevates_to_standard_on_new_package_without_prompt(self) -> None:
        lock = _lockfile_payload(self.wheels, [_wheel_pkg('httpx-lite', '1.0.0', sha256=SHA_A)])
        decision = evaluate_dependency_decision(
            profile=self.wheels,
            requested_mode='FAST',
            user_mode='beginner',
            candidate_lockfile=lock,
        )
        self.assertIsInstance(decision, DependencyPolicyDecision)
        self.assertEqual(decision.decision, 'ALLOW')
        self.assertEqual(decision.reason_code, 'DEPENDENCIES_ALLOWED_FAST_ELEVATED_TO_STANDARD')
        self.assertIsNone(decision.category)
        self.assertIsNone(decision.explanation)
        self.assertEqual(decision.requested_mode, 'FAST')
        self.assertEqual(decision.effective_mode, 'STANDARD')
        self.assertTrue(decision.mode_elevated)
        self.assertEqual(decision.elevation_reason_code, 'NEW_PACKAGE_ELEVATES_FAST_TO_STANDARD')
        self.assertFalse(decision.requires_user_confirmation)
        self.assertFalse(decision.requires_user_package_prompt)
        self.assertFalse(decision.expose_package_list)
        self.assertEqual(decision.new_packages, ('httpx-lite',))
        self.assertEqual(len(decision.packages_evidence), 1)
        self.assertEqual(decision.packages_evidence[0]['source_classification'], 'new_package')

        # JSON round-trip and immutability
        serialized = json.dumps(decision.to_dict(), sort_keys=True, allow_nan=False)
        self.assertEqual(json.loads(serialized), decision.to_dict())
        with self.assertRaises(TypeError):
            decision.packages_evidence[0]['name'] = 'tampered'  # type: ignore[index]

    def test_fast_stays_fast_when_covered_by_baseline_or_preinstalled_and_precedence(self) -> None:
        profile = StackDependencyProfile(
            stack_profile='python3-wheels-pre',
            ecosystem='python-wheel-v1',
            allow_external_packages=True,
            allowed_registries=('files.pythonhosted.org',),
            allowed_artifact_kinds=('wheel',),
            allowed_wheel_platforms=('any',),
            preinstalled_packages=(PinnedPackageRef('pre-pkg', '1.0.0', SHA_A),),
            script_exceptions=(),
            max_packages=8,
            max_package_bytes=1024 * 1024,
            max_total_bytes=4 * 1024 * 1024,
        )
        baseline = validate_lockfile(
            _lockfile_payload(
                profile,
                [
                    _wheel_pkg('pre-pkg', '1.0.0', sha256=SHA_A, registry='stack-profile'),
                    _wheel_pkg('base-pkg', '2.0.0', sha256=SHA_B),
                ],
            ),
            profile=profile,
        )
        decision = evaluate_dependency_decision(
            profile=profile,
            requested_mode='FAST',
            user_mode='advanced',
            candidate_lockfile=baseline,
            approved_baseline_lockfile=baseline,
        )
        self.assertEqual(decision.decision, 'ALLOW')
        self.assertEqual(decision.reason_code, 'DEPENDENCIES_ALLOWED')
        self.assertEqual(decision.effective_mode, 'FAST')
        self.assertFalse(decision.mode_elevated)
        self.assertIsNone(decision.elevation_reason_code)
        self.assertTrue(decision.expose_package_list)
        self.assertEqual(decision.new_packages, ())

        by_name = {item['name']: item for item in decision.packages_evidence}
        # Precedence: 'preinstalled' > 'baseline_approved' > 'new_package'
        self.assertEqual(by_name['pre-pkg']['source_classification'], 'preinstalled')
        self.assertEqual(by_name['base-pkg']['source_classification'], 'baseline_approved')

        # Changing sha256 of baseline package counts as new package and elevates FAST -> STANDARD
        changed = _lockfile_payload(
            profile,
            [
                _wheel_pkg('pre-pkg', '1.0.0', sha256=SHA_A, registry='stack-profile'),
                _wheel_pkg('base-pkg', '2.0.0', sha256=SHA_C),
            ],
        )
        decision_changed = evaluate_dependency_decision(
            profile=profile,
            requested_mode='FAST',
            user_mode='beginner',
            candidate_lockfile=changed,
            approved_baseline_lockfile=baseline,
        )
        self.assertTrue(decision_changed.mode_elevated)
        self.assertEqual(decision_changed.effective_mode, 'STANDARD')
        self.assertEqual(decision_changed.new_packages, ('base-pkg',))

        # DEEP never downgrades
        decision_deep = evaluate_dependency_decision(
            profile=profile,
            requested_mode='DEEP',
            user_mode='beginner',
            candidate_lockfile=changed,
            approved_baseline_lockfile=baseline,
        )
        self.assertEqual(decision_deep.effective_mode, 'DEEP')
        self.assertFalse(decision_deep.mode_elevated)

    def test_install_scripts_denied_by_default_with_mode_specific_adr025_cards(self) -> None:
        lock = _lockfile_payload(
            self.wheels,
            [_wheel_pkg('scripted-pkg', '1.0.0', sha256=SHA_A, requires_install_script=True)],
        )
        beginner = evaluate_dependency_decision(
            profile=self.wheels,
            requested_mode='FAST',
            user_mode='beginner',
            candidate_lockfile=lock,
        )
        self.assertEqual(beginner.decision, 'DENY')
        self.assertEqual(beginner.reason_code, 'INSTALL_SCRIPT_DENIED')
        self.assertEqual(beginner.category, 'POLICY_VIOLATION')
        # FAST + new package still records elevation consistently on DENY
        self.assertEqual(beginner.effective_mode, 'STANDARD')
        self.assertTrue(beginner.mode_elevated)
        self.assertIsInstance(beginner.explanation, MappingProxyType)
        self.assertIs(beginner.explanation['allows_bypass'], False)
        self.assertNotIn('exceção', beginner.explanation['safe_next_action'].lower())

        advanced = evaluate_dependency_decision(
            profile=self.wheels,
            requested_mode='STANDARD',
            user_mode='advanced',
            candidate_lockfile=lock,
        )
        self.assertEqual(advanced.decision, 'DENY')
        self.assertEqual(advanced.reason_code, 'INSTALL_SCRIPT_DENIED')
        self.assertIs(advanced.explanation['allows_bypass'], False)
        self.assertIn('exceção', advanced.explanation['safe_next_action'].lower())

    def test_lockfile_errors_take_precedence_over_advanced_exception_errors(self) -> None:
        valid = _lockfile_payload(self.wheels, [_wheel_pkg()])
        package = _wheel_pkg()
        del package['sha256']
        invalid = _lockfile_payload(self.wheels, [package])
        for field, candidate, baseline in (
            ('candidate_lockfile', invalid, valid),
            ('approved_baseline_lockfile', valid, invalid),
        ):
            with self.subTest(field=field):
                with self.assertRaises(DependencyPolicyError) as ctx:
                    evaluate_dependency_decision(
                        profile=self.wheels,
                        requested_mode='STANDARD',
                        user_mode='advanced',
                        candidate_lockfile=candidate,
                        approved_baseline_lockfile=baseline,
                        advanced_script_exceptions=bytearray(),  # type: ignore[arg-type]
                    )
                self.assertEqual(ctx.exception.reason_code, 'MISSING_OR_INVALID_HASH')

    def test_beginner_cards_for_unsupported_packages_offer_plain_alternatives(self) -> None:
        for package, reason_code in (
            (
                _wheel_pkg('alpha', artifact_kind='sdist', requires_install_script=True),
                'UNSUPPORTED_ARTIFACT_KIND',
            ),
            (
                _wheel_pkg('beta', filename='beta-1.2.3-cp313-cp313-linux_x86_64.whl'),
                'UNSUPPORTED_NATIVE_PACKAGE',
            ),
        ):
            with self.subTest(reason_code=reason_code):
                decision = evaluate_dependency_decision(
                    profile=self.wheels,
                    requested_mode='STANDARD',
                    user_mode='beginner',
                    candidate_lockfile=_lockfile_payload(self.wheels, [package]),
                )
                self.assertEqual(decision.reason_code, reason_code)
                self.assertIs(decision.explanation['allows_bypass'], False)
                action = decision.explanation['safe_next_action'].lower()
                self.assertIn('python', action)
                self.assertNotIn('wheel', action)
                self.assertNotIn('.whl', action)
                self.assertNotIn('exceção', action)

    def test_allows_wheel_with_py3_in_compound_python_tag(self) -> None:
        package = _wheel_pkg('alpha', filename='alpha-1.2.3-py2.py3-none-any.whl')
        decision = evaluate_dependency_decision(
            profile=self.wheels,
            requested_mode='STANDARD',
            user_mode='beginner',
            candidate_lockfile=_lockfile_payload(self.wheels, [package]),
        )
        self.assertEqual(decision.decision, 'ALLOW')
        self.assertEqual(decision.violations, ())

    def test_script_exception_requires_exact_triple_and_never_works_in_beginner_mode(self) -> None:
        exc = ScriptExceptionApproval(
            name='scripted-pkg',
            version='1.0.0',
            sha256=SHA_A,
            source='advanced_user_decision',
            actor_route='OPERATOR_LOCAL',
            reason='Revisão técnica aprovou script offline verificado.',
            approved_at=TS_UTC,
        )
        lock = _lockfile_payload(
            self.wheels,
            [_wheel_pkg('scripted-pkg', '1.0.0', sha256=SHA_A, requires_install_script=True)],
        )

        # Beginner cannot pass advanced_script_exceptions
        with self.assertRaises(DependencyPolicyError) as ctx:
            evaluate_dependency_decision(
                profile=self.wheels,
                requested_mode='STANDARD',
                user_mode='beginner',
                candidate_lockfile=lock,
                advanced_script_exceptions=(exc,),
            )
        self.assertEqual(ctx.exception.reason_code, 'BEGINNER_MODE_SCRIPT_EXCEPTION_FORBIDDEN')

        # bytearray/memoryview/str/bytes/Mapping rejected for advanced_script_exceptions even when empty
        for bad_seq in (bytearray(), memoryview(b''), b'', '', {}):
            with self.assertRaises(DependencyPolicyError) as ctx:
                evaluate_dependency_decision(
                    profile=self.wheels,
                    requested_mode='STANDARD',
                    user_mode='advanced',
                    candidate_lockfile=lock,
                    advanced_script_exceptions=bad_seq,  # type: ignore[arg-type]
                )
            self.assertEqual(ctx.exception.reason_code, 'INVALID_SCRIPT_EXCEPTION')

        # Injecting source='stack_profile' via advanced_script_exceptions is rejected
        forged_profile_exc = ScriptExceptionApproval(
            name='scripted-pkg',
            version='1.0.0',
            sha256=SHA_A,
            source='stack_profile',
            actor_route='STACK_PROFILE_RELEASE',
            reason='Tentativa de forjar exceção do perfil.',
            approved_at=TS_UTC,
        )
        with self.assertRaises(DependencyPolicyError) as ctx:
            evaluate_dependency_decision(
                profile=self.wheels,
                requested_mode='STANDARD',
                user_mode='advanced',
                candidate_lockfile=lock,
                advanced_script_exceptions=(forged_profile_exc,),
            )
        self.assertEqual(ctx.exception.reason_code, 'INVALID_SCRIPT_EXCEPTION')

        # Duplicate advanced_script_exceptions rejected
        with self.assertRaises(DependencyPolicyError) as ctx:
            evaluate_dependency_decision(
                profile=self.wheels,
                requested_mode='STANDARD',
                user_mode='advanced',
                candidate_lockfile=lock,
                advanced_script_exceptions=(exc, exc),
            )
        self.assertEqual(ctx.exception.reason_code, 'DUPLICATE_SCRIPT_EXCEPTION')

        # Overlap between advanced_script_exceptions and profile.script_exceptions -> DUPLICATE_SCRIPT_EXCEPTION
        profile_with_exc = StackDependencyProfile(
            stack_profile='python3-wheels-with-exc',
            ecosystem='python-wheel-v1',
            allow_external_packages=True,
            allowed_registries=('files.pythonhosted.org',),
            allowed_artifact_kinds=('wheel',),
            allowed_wheel_platforms=('any',),
            preinstalled_packages=(),
            script_exceptions=(
                ScriptExceptionApproval(
                    name='scripted-pkg',
                    version='1.0.0',
                    sha256=SHA_A,
                    source='stack_profile',
                    actor_route='STACK_PROFILE_RELEASE',
                    reason='Exceção fixa do perfil.',
                    approved_at=TS_UTC,
                ),
            ),
            max_packages=8,
            max_package_bytes=1024 * 1024,
            max_total_bytes=4 * 1024 * 1024,
        )
        with self.assertRaises(DependencyPolicyError) as ctx:
            evaluate_dependency_decision(
                profile=profile_with_exc,
                requested_mode='STANDARD',
                user_mode='advanced',
                candidate_lockfile=_lockfile_payload(
                    profile_with_exc,
                    [_wheel_pkg('scripted-pkg', '1.0.0', sha256=SHA_A, requires_install_script=True)],
                ),
                advanced_script_exceptions=(exc,),
            )
        self.assertEqual(ctx.exception.reason_code, 'DUPLICATE_SCRIPT_EXCEPTION')

        # Exceeding MAX_ADVANCED_SCRIPT_EXCEPTIONS (> 64) -> INVALID_SCRIPT_EXCEPTION
        too_many_excs = tuple(
            ScriptExceptionApproval(
                name=f'pkg-{i}',
                version='1.0.0',
                sha256=f'{i:064x}',
                source='advanced_user_decision',
                actor_route='OPERATOR_LOCAL',
                reason='Exceção de teste.',
                approved_at=TS_UTC,
            )
            for i in range(65)
        )
        with self.assertRaises(DependencyPolicyError) as ctx:
            evaluate_dependency_decision(
                profile=self.wheels,
                requested_mode='STANDARD',
                user_mode='advanced',
                candidate_lockfile=lock,
                advanced_script_exceptions=too_many_excs,
            )
        self.assertEqual(ctx.exception.reason_code, 'INVALID_SCRIPT_EXCEPTION')

        # Invalid or mismatched-profile approved_baseline_lockfile rejected fail-closed
        stdlib = get_builtin_dependency_profile('python3-stdlib-web-v1')
        with self.assertRaises(DependencyPolicyError) as ctx:
            evaluate_dependency_decision(
                profile=self.wheels,
                requested_mode='FAST',
                user_mode='beginner',
                candidate_lockfile=lock,
                approved_baseline_lockfile=_lockfile_payload(stdlib, []),
            )
        self.assertEqual(ctx.exception.reason_code, 'INVALID_LOCKFILE_SCHEMA')

        # Invalid requested_mode / user_mode rejected fail-closed
        with self.assertRaises(DependencyPolicyError) as ctx:
            evaluate_dependency_decision(
                profile=self.wheels,
                requested_mode='TURBO',
                user_mode='advanced',
                candidate_lockfile=lock,
            )
        self.assertEqual(ctx.exception.reason_code, 'INVALID_RISK_MODE')

        with self.assertRaises(DependencyPolicyError) as ctx:
            evaluate_dependency_decision(
                profile=self.wheels,
                requested_mode='STANDARD',
                user_mode='root',
                candidate_lockfile=lock,
            )
        self.assertEqual(ctx.exception.reason_code, 'INVALID_USER_MODE')

        # Advanced exact triple matches -> ALLOW
        ok = evaluate_dependency_decision(
            profile=self.wheels,
            requested_mode='STANDARD',
            user_mode='advanced',
            candidate_lockfile=lock,
            advanced_script_exceptions=(exc,),
        )
        self.assertEqual(ok.decision, 'ALLOW')
        self.assertEqual(len(ok.applied_script_exceptions), 1)
        self.assertEqual(ok.applied_script_exceptions[0]['source'], 'advanced_user_decision')
        self.assertEqual(ok.packages_evidence[0]['script_exception_source'], 'advanced_user_decision')

        # Hash or version mismatch invalidates exception -> DENY
        for bad_lock in (
            _lockfile_payload(
                self.wheels,
                [_wheel_pkg('scripted-pkg', '1.0.0', sha256=SHA_B, requires_install_script=True)],
            ),
            _lockfile_payload(
                self.wheels,
                [_wheel_pkg('scripted-pkg', '1.0.1', sha256=SHA_A, requires_install_script=True)],
            ),
        ):
            denied = evaluate_dependency_decision(
                profile=self.wheels,
                requested_mode='STANDARD',
                user_mode='advanced',
                candidate_lockfile=bad_lock,
                advanced_script_exceptions=(exc,),
            )
            self.assertEqual(denied.decision, 'DENY')
            self.assertEqual(denied.reason_code, 'INSTALL_SCRIPT_DENIED')
            self.assertEqual(denied.applied_script_exceptions, ())

    def test_exception_never_widens_artifact_kind_or_wheel_platform_and_violation_precedence(self) -> None:
        # sdist with matching advanced exception is STILL denied in wheel-only profile AND exception not credited
        sdist_exc = ScriptExceptionApproval(
            name='src-only',
            version='1.0.0',
            sha256=SHA_A,
            source='advanced_user_decision',
            actor_route='OPERATOR_LOCAL',
            reason='Tentativa de exceção em sdist.',
            approved_at=TS_UTC,
        )
        sdist_lock = _lockfile_payload(
            self.wheels,
            [_wheel_pkg('src-only', '1.0.0', artifact_kind='sdist', sha256=SHA_A, requires_install_script=True)],
        )
        denied_sdist = evaluate_dependency_decision(
            profile=self.wheels,
            requested_mode='STANDARD',
            user_mode='advanced',
            candidate_lockfile=sdist_lock,
            advanced_script_exceptions=(sdist_exc,),
        )
        self.assertEqual(denied_sdist.decision, 'DENY')
        self.assertEqual(denied_sdist.reason_code, 'UNSUPPORTED_ARTIFACT_KIND')
        self.assertEqual(denied_sdist.applied_script_exceptions, ())
        self.assertIsNone(denied_sdist.packages_evidence[0]['script_exception_source'])
        self.assertEqual([v['reason_code'] for v in denied_sdist.violations], ['UNSUPPORTED_ARTIFACT_KIND'])

        # sdist WITHOUT exception records BOTH UNSUPPORTED_ARTIFACT_KIND and INSTALL_SCRIPT_DENIED
        denied_sdist_no_exc = evaluate_dependency_decision(
            profile=self.wheels,
            requested_mode='STANDARD',
            user_mode='advanced',
            candidate_lockfile=sdist_lock,
        )
        self.assertEqual(denied_sdist_no_exc.reason_code, 'UNSUPPORTED_ARTIFACT_KIND')
        self.assertEqual(
            [v['reason_code'] for v in denied_sdist_no_exc.violations],
            ['UNSUPPORTED_ARTIFACT_KIND', 'INSTALL_SCRIPT_DENIED'],
        )

        # Step 2 (UNSUPPORTED_NATIVE_PACKAGE) + requires_install_script=True:
        # (a) with matching exception -> denied, exception NOT credited; (b) without -> both violations recorded
        native_script_lock = _lockfile_payload(
            self.wheels,
            [
                _wheel_pkg(
                    'native-script',
                    '1.0.0',
                    filename='native_script-1.0.0-cp313-cp313-manylinux_2_17_x86_64.whl',
                    sha256=SHA_B,
                    requires_install_script=True,
                )
            ],
        )
        native_exc = ScriptExceptionApproval(
            name='native-script',
            version='1.0.0',
            sha256=SHA_B,
            source='advanced_user_decision',
            actor_route='OPERATOR_LOCAL',
            reason='Tentativa de exceção em wheel nativa.',
            approved_at=TS_UTC,
        )
        denied_native_with_exc = evaluate_dependency_decision(
            profile=self.wheels,
            requested_mode='STANDARD',
            user_mode='advanced',
            candidate_lockfile=native_script_lock,
            advanced_script_exceptions=(native_exc,),
        )
        self.assertEqual(denied_native_with_exc.decision, 'DENY')
        self.assertEqual(denied_native_with_exc.reason_code, 'UNSUPPORTED_NATIVE_PACKAGE')
        self.assertEqual(denied_native_with_exc.applied_script_exceptions, ())
        self.assertIsNone(denied_native_with_exc.packages_evidence[0]['script_exception_source'])
        self.assertEqual([v['reason_code'] for v in denied_native_with_exc.violations], ['UNSUPPORTED_NATIVE_PACKAGE'])

        denied_native_no_exc = evaluate_dependency_decision(
            profile=self.wheels,
            requested_mode='STANDARD',
            user_mode='advanced',
            candidate_lockfile=native_script_lock,
        )
        self.assertEqual(denied_native_no_exc.reason_code, 'UNSUPPORTED_NATIVE_PACKAGE')
        self.assertEqual(
            [v['reason_code'] for v in denied_native_no_exc.violations],
            ['UNSUPPORTED_NATIVE_PACKAGE', 'INSTALL_SCRIPT_DENIED'],
        )

        # Native wheel or non-py3 tag (e.g. py313 / notpy3 / cp313-cp313-manylinux) denied
        for bad_whl in (
            'native-1.0.0-cp313-cp313-manylinux_2_17_x86_64.whl',
            'native-1.0.0-py313-none-any.whl',
            'native-1.0.0-notpy3-none-any.whl',
            'native-1.0.0-py2-none-any.whl',
            'native-1.0.0-py3-abi3-any.whl',
        ):
            with self.subTest(wheel=bad_whl):
                lock = _lockfile_payload(self.wheels, [_wheel_pkg('native', '1.0.0', filename=bad_whl, sha256=SHA_B)])
                res = evaluate_dependency_decision(
                    profile=self.wheels,
                    requested_mode='STANDARD',
                    user_mode='advanced',
                    candidate_lockfile=lock,
                )
                self.assertEqual(res.decision, 'DENY')
                self.assertEqual(res.reason_code, 'UNSUPPORTED_NATIVE_PACKAGE')

        # Multiple simultaneous violations follow fixed precedence:
        # UNSUPPORTED_ARTIFACT_KIND > UNSUPPORTED_NATIVE_PACKAGE > INSTALL_SCRIPT_DENIED
        multi_lock = _lockfile_payload(
            self.wheels,
            [
                _wheel_pkg('a-script', '1.0.0', sha256=SHA_A, requires_install_script=True),
                _wheel_pkg('b-native', '1.0.0', filename='b_native-1.0.0-cp313-cp313-linux_x86_64.whl', sha256=SHA_B),
                _wheel_pkg('c-sdist', '1.0.0', artifact_kind='sdist', sha256=SHA_C, requires_install_script=True),
            ],
        )
        multi = evaluate_dependency_decision(
            profile=self.wheels,
            requested_mode='STANDARD',
            user_mode='beginner',
            candidate_lockfile=multi_lock,
        )
        self.assertEqual(multi.decision, 'DENY')
        self.assertEqual(multi.reason_code, 'UNSUPPORTED_ARTIFACT_KIND')
        codes = {v['reason_code'] for v in multi.violations}
        self.assertEqual(codes, {'INSTALL_SCRIPT_DENIED', 'UNSUPPORTED_NATIVE_PACKAGE', 'UNSUPPORTED_ARTIFACT_KIND'})
        # what_happened must cite ONLY packages matching primary_reason_code (not wheels from other violations)
        self.assertIn('c-sdist', multi.explanation['what_happened'])
        self.assertNotIn('a-script', multi.explanation['what_happened'])
        self.assertNotIn('b-native', multi.explanation['what_happened'])
        # Immutability of DependencyPolicyDecision, explanation and violations
        with self.assertRaises(TypeError):
            multi.explanation['allows_bypass'] = True  # type: ignore[index]
        with self.assertRaises(TypeError):
            multi.violations[0]['reason_code'] = 'TAMPERED'  # type: ignore[index]
        with self.assertRaises(AttributeError):
            multi.decision = 'ALLOW'  # type: ignore[misc]

        # Profile that explicitly allows ('wheel', 'sdist') CAN exercise sdist + B2.5(d)
        sdist_profile = StackDependencyProfile(
            stack_profile='python3-sdist-fixture',
            ecosystem='python-wheel-v1',
            allow_external_packages=True,
            allowed_registries=('files.pythonhosted.org',),
            allowed_artifact_kinds=('wheel', 'sdist'),
            allowed_wheel_platforms=('any',),
            preinstalled_packages=(),
            script_exceptions=(
                ScriptExceptionApproval(
                    name='src-only',
                    version='1.0.0',
                    sha256=SHA_A,
                    source='stack_profile',
                    actor_route='STACK_PROFILE_RELEASE',
                    reason='Exceção declarada na política do perfil fixture.',
                    approved_at=TS_UTC,
                ),
            ),
            max_packages=8,
            max_package_bytes=1024 * 1024,
            max_total_bytes=4 * 1024 * 1024,
        )
        allowed_sdist = evaluate_dependency_decision(
            profile=sdist_profile,
            requested_mode='STANDARD',
            user_mode='beginner',
            candidate_lockfile=_lockfile_payload(
                sdist_profile,
                [_wheel_pkg('src-only', '1.0.0', artifact_kind='sdist', sha256=SHA_A, requires_install_script=True)],
            ),
        )
        self.assertEqual(allowed_sdist.decision, 'ALLOW')
        self.assertEqual(allowed_sdist.applied_script_exceptions[0]['source'], 'stack_profile')
        self.assertEqual(allowed_sdist.packages_evidence[0]['script_exception_source'], 'stack_profile')


if __name__ == '__main__':
    unittest.main()
