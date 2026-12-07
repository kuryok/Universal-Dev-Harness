from dataclasses import FrozenInstanceError, replace
import errno
from hashlib import sha256
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from udh.knowledge import skill_catalog
from udh.knowledge.skill_catalog import SkillCatalogError, load_skill, select_skills


SKILL_ID = 'grill-with-docs-udh'
PIN = '0013c3849856ad8f629b9b19a9260be26583a7b715b1ba713016739fa4de7f27'
RELATIVE_PATH = 'openspec/changes/discover-plan-tickets/skills/grill-with-docs-udh/SKILL.md'
ASSET = Path(__file__).parent.parent / RELATIVE_PATH
SECURITY_ID = 'security-best-practices'
SECURITY_PROFILES = ('python3-stdlib-web-v1', 'python3-wheels-web-v1')
POSIX = (hasattr(os, 'O_NOFOLLOW') and hasattr(os, 'O_DIRECTORY') and hasattr(os, 'O_NONBLOCK')
         and os.open in os.supports_dir_fd
         and os.stat in os.supports_dir_fd and os.stat in os.supports_follow_symlinks)


class CatalogTests(unittest.TestCase):
    def assert_reason(self, reason, call, *args, **kwargs):
        with self.assertRaises(SkillCatalogError) as caught:
            call(*args, **kwargs)
        self.assertEqual(caught.exception.reason_code, reason)

    def test_selects_by_phase_and_explicit_stack_without_io(self):
        entry, = select_skills(phase='DISCOVER')
        self.assertEqual((entry.skill_id, entry.relative_path, entry.sha256), (SKILL_ID, RELATIVE_PATH, PIN))
        self.assertEqual(entry.phases, ('DISCOVER', 'SPEC'))
        self.assertIsNone(entry.stack_profiles)
        scoped = replace(entry, skill_id='a-scoped', stack_profiles=('python3-stdlib-web-v1',))
        with patch.object(skill_catalog, '_CATALOG', (entry, scoped)), patch.object(
            skill_catalog.os, 'open', side_effect=AssertionError('unexpected I/O')
        ):
            for phase in ('DISCOVER', 'SPEC'):
                self.assertEqual(select_skills(phase=phase), (entry,))
                self.assertEqual(select_skills(phase=phase, stack_profile='other-stack'), (entry,))
                self.assertEqual(select_skills(phase=phase, stack_profile='python3-stdlib-web-v1'),
                                 (scoped, entry))
            for phase in ('PLAN', 'REVIEW'):
                self.assertEqual(select_skills(phase=phase, stack_profile='python3-stdlib-web-v1'), ())

    def test_invalid_selection_and_unknown_ids_fail_before_platform_or_io(self):
        with patch.object(skill_catalog.os, 'open', side_effect=AssertionError('unexpected I/O')):
            for phase in ('discover', 'EXECUTE', [], True, None):
                self.assert_reason('INVALID_SKILL_SELECTION', select_skills, phase=phase)
            for stack in ('Python', 'a--b', 'a/b', 'a\n', 'é', 'x' * 65, 0, ''):
                self.assert_reason('INVALID_SKILL_SELECTION', select_skills, phase='DISCOVER', stack_profile=stack)
            for skill_id in ('unknown-skill', '../SKILL.md', [], None):
                self.assert_reason('SKILL_NOT_ALLOWLISTED', load_skill, skill_id, phase='DISCOVER')
            self.assert_reason('SKILL_NOT_ELIGIBLE', load_skill, SKILL_ID, phase='PLAN')
            self.assert_reason('INVALID_SKILL_PATH', skill_catalog._load_configured_skill,
                               SKILL_ID, Path('relative.md'), phase='DISCOVER')

    def test_security_skill_selection_and_override_restrictions(self):
        with patch.object(skill_catalog.os, 'open', side_effect=AssertionError('unexpected I/O')):
            self.assertEqual(select_skills(phase='REVIEW'), ())
            for profile in SECURITY_PROFILES:
                self.assertEqual([entry.skill_id for entry in select_skills(phase='REVIEW', stack_profile=profile)],
                                 [SECURITY_ID])
                for phase in ('DISCOVER', 'SPEC', 'PLAN'):
                    self.assert_reason('SKILL_NOT_ELIGIBLE', load_skill, SECURITY_ID, phase=phase,
                                       stack_profile=profile)
                self.assert_reason('SKILL_NOT_ELIGIBLE', skill_catalog._load_configured_skill, SECURITY_ID,
                                   Path('override.md'), phase='REVIEW', stack_profile=profile)
            for profile in (None, 'other-stack'):
                self.assert_reason('SKILL_NOT_ELIGIBLE', load_skill, SECURITY_ID, phase='REVIEW',
                                   stack_profile=profile)

    def test_missing_platform_capabilities_fail_without_io(self):
        with patch.object(skill_catalog, '_POSIX_OPEN', False), patch.object(
            skill_catalog.os, 'open', side_effect=AssertionError('unexpected I/O')
        ):
            self.assert_reason('SKILL_PLATFORM_UNSUPPORTED', load_skill, SKILL_ID, phase='DISCOVER')

    def test_validates_hash_before_decoding_at_the_read_boundary(self):
        raw = b'\xff'
        with patch.object(skill_catalog, '_read_raw', return_value=raw):
            self.assert_reason('SKILL_HASH_MISMATCH', load_skill, SKILL_ID, phase='DISCOVER')
            entry, = select_skills(phase='DISCOVER')
            with patch.object(skill_catalog, '_CATALOG', (replace(entry, sha256=sha256(raw).hexdigest()),)):
                self.assert_reason('SKILL_INVALID_UTF8', load_skill, SKILL_ID, phase='DISCOVER')


@unittest.skipUnless(POSIX, 'abertura ancorada exige POSIX')
class PosixSkillTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.target = self.root / 'SKILL.md'
        self.raw = ASSET.read_bytes().replace(b'\r\n', b'\n')
        self.assertEqual((len(self.raw), sha256(self.raw).hexdigest()), (3042, PIN))

    def load(self, path=None):
        return skill_catalog._load_configured_skill(SKILL_ID, path or self.target, phase='DISCOVER')

    def assert_reason(self, reason, path=None):
        with self.assertRaises(SkillCatalogError) as caught:
            self.load(path)
        self.assertEqual(caught.exception.reason_code, reason)
        self.assertNotIn(str(self.root), str(caught.exception))

    def test_loads_real_pin_regardless_of_cwd_and_returns_immutable_provenance(self):
        previous = Path.cwd()
        os.chdir(self.root)
        try:
            loaded = load_skill(SKILL_ID, phase='SPEC')
        finally:
            os.chdir(previous)
        self.assertEqual((loaded.entry.relative_path, loaded.entry.sha256), (RELATIVE_PATH, PIN))
        self.assertEqual((loaded.size_bytes, loaded.text.encode('utf-8')), (3042, self.raw))
        self.assertEqual(dict(loaded.trust_boundary), dict(
            trust_level='untrusted', source_kind='skill', is_normative=False,
            grants_permissions=False, is_approval_evidence=False,
        ))
        with self.assertRaises(TypeError):
            loaded.trust_boundary['grants_permissions'] = True
        with self.assertRaises(FrozenInstanceError):
            loaded.entry.sha256 = 'wrong'

    def test_identical_configured_copy_and_revalidation(self):
        self.target.write_bytes(self.raw)
        self.assertEqual(self.load(), load_skill(SKILL_ID, phase='DISCOVER'))
        for changed in (b'different', self.raw.replace(b'\n', b'\r\n')):
            self.target.write_bytes(changed)
            self.assert_reason('SKILL_HASH_MISMATCH')

    def test_security_skill_loads_exactly_one_reference_per_profile(self):
        for profile in SECURITY_PROFILES:
            with self.subTest(profile=profile):
                loaded = load_skill(SECURITY_ID, phase='REVIEW', stack_profile=profile)
                reference, = loaded.references
                self.assertTrue(reference.relative_path.endswith('/references/python-general-backend-security.md'))
                raw = reference.text.encode('utf-8')
                self.assertEqual((reference.size_bytes, reference.sha256), (len(raw), sha256(raw).hexdigest()))
                self.assertEqual(reference.trust_boundary, loaded.trust_boundary)
                self.assertFalse(reference.trust_boundary['grants_permissions'])
                with self.assertRaises(FrozenInstanceError):
                    reference.text = 'alteração'

    def test_security_skill_fails_closed_on_reference_changes(self):
        profile = SECURITY_PROFILES[0]
        loaded = load_skill(SECURITY_ID, phase='REVIEW', stack_profile=profile)
        reference, = loaded.references
        for relative_path, text in ((loaded.entry.relative_path, loaded.text),
                                    (reference.relative_path, reference.text)):
            asset = self.root / relative_path
            asset.parent.mkdir(parents=True, exist_ok=True)
            asset.write_bytes(text.encode('utf-8'))
        reference_path = self.root / reference.relative_path
        with patch.object(skill_catalog, '__file__', str(self.root / 'udh/knowledge/skill_catalog.py')):
            self.assertEqual(load_skill(SECURITY_ID, phase='REVIEW', stack_profile=profile), loaded)
            reference_path.write_bytes(b'changed')
            with self.assertRaisesRegex(SkillCatalogError, 'SKILL_HASH_MISMATCH'):
                load_skill(SECURITY_ID, phase='REVIEW', stack_profile=profile)
            reference_path.unlink()
            with self.assertRaisesRegex(SkillCatalogError, 'SKILL_NOT_FOUND'):
                load_skill(SECURITY_ID, phase='REVIEW', stack_profile=profile)
            target = self.root / 'copy.md'
            target.write_bytes(reference.text.encode('utf-8'))
            reference_path.symlink_to(target)
            with self.assertRaisesRegex(SkillCatalogError, 'SKILL_SYMLINK_FORBIDDEN'):
                load_skill(SECURITY_ID, phase='REVIEW', stack_profile=profile)

    def test_absent_links_nonregular_and_oversized_paths(self):
        self.assert_reason('SKILL_NOT_FOUND')
        self.target.symlink_to(self.root / 'absent')
        self.assert_reason('SKILL_SYMLINK_FORBIDDEN')
        self.target.unlink()
        real = self.root / 'real'
        real.mkdir()
        parent_link = self.root / 'link'
        parent_link.symlink_to(real, target_is_directory=True)
        self.assert_reason('SKILL_SYMLINK_FORBIDDEN', parent_link / 'SKILL.md')
        self.target.mkdir()
        self.assert_reason('SKILL_NOT_REGULAR_FILE')
        self.target.rmdir()
        os.mkfifo(self.target)
        self.assert_reason('SKILL_NOT_REGULAR_FILE')
        self.target.unlink()
        self.target.write_bytes(b'a' * 65537)
        self.assert_reason('SKILL_SIZE_LIMIT_EXCEEDED')

    def test_rejects_permission_error_without_exposing_os_message(self):
        original = os.stat

        def denied(path, **kwargs):
            if path == self.target.name:
                raise PermissionError(errno.EACCES, str(self.target))
            return original(path, **kwargs)

        with patch.object(os, 'stat', side_effect=denied):
            self.assert_reason('SKILL_UNREADABLE')

    def test_rejects_replacement_between_inspection_and_open_and_closes_fds(self):
        self.target.write_bytes(self.raw)
        replacement = self.root / 'replacement'
        replacement.write_bytes(self.raw)
        original = os.open
        opened = []
        closed = []
        native_close = os.close

        def open_then_swap(path, flags, **kwargs):
            if path == self.target.name:
                self.target.unlink()
                replacement.rename(self.target)
            descriptor = original(path, flags, **kwargs)
            opened.append(descriptor)
            return descriptor

        def close(descriptor):
            native_close(descriptor)
            closed.append(descriptor)

        with (
            patch.object(skill_catalog, '_POSIX_OPEN', True),
            patch.object(os, 'open', side_effect=open_then_swap),
            patch.object(os, 'close', side_effect=close),
        ):
            self.assert_reason('SKILL_CONCURRENT_MODIFICATION')
        self.assertTrue(opened)
        self.assertCountEqual(opened, closed)

    def test_rejects_replacement_during_read_and_growth_after_fstat(self):
        native_read = os.read

        for grow, reason in ((False, 'SKILL_CONCURRENT_MODIFICATION'), (True, 'SKILL_SIZE_LIMIT_EXCEEDED')):
            with self.subTest(grow=grow):
                self.target.write_bytes(self.raw)
                mutated = False

                def read(descriptor, count):
                    nonlocal mutated
                    if not mutated:
                        mutated = True
                        if grow:
                            with self.target.open('ab') as stream:
                                stream.write(b'x' * 65536)
                        else:
                            replacement = self.root / 'replacement'
                            replacement.write_bytes(self.raw)
                            replacement.replace(self.target)
                    return native_read(descriptor, min(count, 4096))

                with patch.object(os, 'read', side_effect=read):
                    self.assert_reason(reason)
