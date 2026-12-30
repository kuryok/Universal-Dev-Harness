"""Testes unitários complementares do registro multi-projeto isolado (FE-23 T1)."""
import os
from pathlib import Path
import stat
import tempfile
import unittest
from uuid import uuid4

from udh.core.project_registry import (
    DEFAULT_PROJECT_ID,
    INITIAL_PROJECT_NAME,
    MAX_MANAGED_PROJECTS,
    ProjectRegistry,
    ProjectRegistryError,
    default_shared_credentials_dir,
    validate_project_id,
)


class ProjectRegistryTests(unittest.TestCase):
    def test_bootstrap_initial_project_permissions_and_reopen_persistence(self):
        with tempfile.TemporaryDirectory(prefix='udh-proj-reg-') as tmp:
            root = Path(tmp) / 'projects-root'
            root.mkdir(mode=0o700)
            shared_creds = default_shared_credentials_dir(root)
            registry = ProjectRegistry(
                root,
                forbidden_overlap_paths=(shared_creds,),
                allowed_shared_credentials_dir=shared_creds,
            )

            active_id, entries = registry.list_projects()
            self.assertEqual(len(entries), 1)
            initial = entries[0]
            self.assertEqual(initial.project_id, active_id)
            self.assertEqual(initial.name, INITIAL_PROJECT_NAME)
            self.assertTrue(initial.managed)
            self.assertEqual(initial.schema_version, 13)

            _, loaded = registry.get_project(active_id)
            assert loaded.paths is not None
            self.assertTrue(loaded.paths.db_path.is_file())
            self.assertTrue(loaded.paths.trust_store_dir.is_dir())
            self.assertTrue(loaded.paths.workspace_dir.is_dir())
            self.assertFalse(loaded.paths.workspace_dir.is_relative_to(loaded.paths.core_dir))
            if os.name == 'posix':
                self.assertEqual(stat.S_IMODE(os.lstat(registry.registry_db_path).st_mode), 0o600)
                self.assertEqual(stat.S_IMODE(os.lstat(loaded.paths.db_path).st_mode), 0o600)
                self.assertEqual(stat.S_IMODE(os.lstat(loaded.paths.workspace_dir).st_mode), 0o700)
                self.assertEqual(stat.S_IMODE(os.lstat(loaded.paths.trust_store_dir).st_mode), 0o700)
                self.assertEqual(stat.S_IMODE(os.lstat(root / '_shared').st_mode), 0o700)

            reopened = ProjectRegistry(
                root,
                forbidden_overlap_paths=(shared_creds,),
                allowed_shared_credentials_dir=shared_creds,
            )
            self.assertEqual(reopened.active_project_id(), active_id)
            _, entries_after = reopened.list_projects()
            self.assertEqual([e.project_id for e in entries_after], [active_id])

    def test_create_idempotency_conflict_name_uniqueness_and_quota(self):
        with tempfile.TemporaryDirectory(prefix='udh-proj-quota-') as tmp:
            root = Path(tmp) / 'root'
            root.mkdir()
            reg = ProjectRegistry(root)
            initial_id = reg.active_project_id()

            created, active_id = reg.create_project(
                name='  Segundo Projeto  ',
                description='  Desc ok  ',
                request_id='req-p2',
            )
            self.assertEqual(active_id, initial_id)
            self.assertEqual(created.name, 'Segundo Projeto')
            self.assertEqual(created.description, 'Desc ok')

            # Replay exato retorna o mesmo projeto sem alterar ativo
            replay, replay_active = reg.create_project(
                name='Segundo Projeto',
                description='Desc ok',
                request_id='req-p2',
            )
            self.assertEqual(replay.project_id, created.project_id)
            self.assertEqual(replay_active, initial_id)

            # Replay divergente retorna 409 STATE_CONFLICT
            with self.assertRaises(ProjectRegistryError) as ctx:
                reg.create_project(name='Outro Nome', description='Desc ok', request_id='req-p2')
            self.assertEqual(ctx.exception.status_code, 409)
            self.assertEqual(ctx.exception.reason_code, 'STATE_CONFLICT')

            # Nome duplicado case-insensitive retorna 409 PROJECT_NAME_CONFLICT
            with self.assertRaises(ProjectRegistryError) as ctx:
                reg.create_project(name='segundo projeto', description='', request_id='req-p2-dup')
            self.assertEqual(ctx.exception.status_code, 409)
            self.assertEqual(ctx.exception.reason_code, 'PROJECT_NAME_CONFLICT')

            # Preencher até a cota fechada de 64
            _, current = reg.list_projects()
            for idx in range(len(current), MAX_MANAGED_PROJECTS):
                reg.create_project(name=f'Projeto {idx + 1}', request_id=f'req-fill-{idx + 1}')

            with self.assertRaises(ProjectRegistryError) as ctx:
                reg.create_project(name='Projeto Excedente', request_id='req-over-quota')
            self.assertEqual(ctx.exception.status_code, 409)
            self.assertEqual(ctx.exception.reason_code, 'PROJECT_LIMIT_EXCEEDED')

    def test_validation_errors_and_not_found(self):
        with tempfile.TemporaryDirectory(prefix='udh-proj-val-') as tmp:
            root = Path(tmp) / 'root'
            root.mkdir()
            reg = ProjectRegistry(root)

            for bad_id in ('../etc', 'DEFAULT', 'not-a-uuid', ''):
                with self.subTest(bad_id=bad_id), self.assertRaises(ProjectRegistryError) as ctx:
                    validate_project_id(bad_id)
                self.assertEqual(ctx.exception.status_code, 400)
                self.assertEqual(ctx.exception.reason_code, 'INVALID_PROJECT_ID')

            for bad_name in ('', '   ', 'a' * 81, 'bad\nname', 'bad\x00name'):
                with self.subTest(bad_name=bad_name), self.assertRaises(ProjectRegistryError) as ctx:
                    reg.create_project(name=bad_name, request_id=f'req-{uuid4()}')
                self.assertEqual(ctx.exception.status_code, 400)
                self.assertEqual(ctx.exception.reason_code, 'INVALID_PROJECT_INPUT')

            for bad_desc in (None, 'x' * 281, 'bad\tdesc'):
                with self.subTest(bad_desc=bad_desc), self.assertRaises(ProjectRegistryError) as ctx:
                    reg.create_project(name=f'ok-{uuid4().hex[:6]}', description=bad_desc, request_id=f'req-{uuid4()}')
                self.assertEqual(ctx.exception.status_code, 400)
                self.assertEqual(ctx.exception.reason_code, 'INVALID_PROJECT_INPUT')

            for bad_req in ('', ' lead', 'trail ', 'bad\nreq', 'r' * 257):
                with self.subTest(bad_req=bad_req), self.assertRaises(ProjectRegistryError) as ctx:
                    reg.create_project(name=f'ok-{uuid4().hex[:6]}', request_id=bad_req)
                self.assertEqual(ctx.exception.status_code, 400)
                self.assertEqual(ctx.exception.reason_code, 'INVALID_PROJECT_INPUT')

            missing = str(uuid4())
            for target in (DEFAULT_PROJECT_ID, missing):
                with self.subTest(target=target), self.assertRaises(ProjectRegistryError) as ctx:
                    reg.get_project(target)
                self.assertEqual(ctx.exception.status_code, 404)
                self.assertEqual(ctx.exception.reason_code, 'PROJECT_NOT_FOUND')

                with self.subTest(select=target), self.assertRaises(ProjectRegistryError) as ctx:
                    reg.set_active_project(target)
                self.assertEqual(ctx.exception.status_code, 404)
                self.assertEqual(ctx.exception.reason_code, 'PROJECT_NOT_FOUND')

    def test_rejects_symlinks_and_overlapping_paths(self):
        with tempfile.TemporaryDirectory(prefix='udh-proj-sym-') as tmp:
            base = Path(tmp)
            real_root = base / 'real-root'
            real_root.mkdir()
            link_root = base / 'link-root'
            try:
                link_root.symlink_to(real_root, target_is_directory=True)
            except OSError:
                self.skipTest('Symlinks não disponíveis neste filesystem.')

            with self.assertRaises(ProjectRegistryError) as ctx:
                ProjectRegistry(link_root)
            self.assertEqual(ctx.exception.status_code, 403)
            self.assertEqual(ctx.exception.reason_code, 'PROJECT_PATH_DENIED')

            # Sobreposição proibida com projects/
            with self.assertRaises(ProjectRegistryError) as ctx:
                ProjectRegistry(real_root, forbidden_overlap_paths=(real_root / 'projects',))
            self.assertEqual(ctx.exception.status_code, 403)
            self.assertEqual(ctx.exception.reason_code, 'PROJECT_PATH_DENIED')

            # Outro caminho sob _shared/ (que não o cofre permitido) também é rejeitado
            forbidden_shared = real_root / '_shared' / 'other'
            forbidden_shared.mkdir(parents=True, exist_ok=True)
            allowed_creds = default_shared_credentials_dir(real_root)
            with self.assertRaises(ProjectRegistryError) as ctx:
                ProjectRegistry(
                    real_root,
                    forbidden_overlap_paths=(allowed_creds, forbidden_shared),
                    allowed_shared_credentials_dir=allowed_creds,
                )
            self.assertEqual(ctx.exception.status_code, 403)
            self.assertEqual(ctx.exception.reason_code, 'PROJECT_PATH_DENIED')

            reg = ProjectRegistry(real_root)
            before_dirs = {p.name for p in reg.projects_dir.iterdir()}

            # Falha em _provision_project_dirs deve limpar o diretório órfão
            from unittest.mock import patch
            with patch('udh.core.project_registry.TrustStore', side_effect=OSError('disk fail')):
                with self.assertRaises(OSError):
                    reg.create_project(name='Falha Limpeza', request_id='req-cleanup')
            after_dirs = {p.name for p in reg.projects_dir.iterdir()}
            self.assertEqual(after_dirs, before_dirs)

            pid = reg.active_project_id()
            _, entry = reg.get_project(pid)
            assert entry.paths is not None

            # Trocar workspace por symlink deve falhar fechado em validate_project_paths e no reopen
            moved_ws = base / 'moved-ws'
            entry.paths.workspace_dir.rename(moved_ws)
            entry.paths.workspace_dir.symlink_to(moved_ws, target_is_directory=True)
            with self.assertRaises(ProjectRegistryError) as ctx:
                reg.validate_project_paths(pid)
            self.assertEqual(ctx.exception.status_code, 403)
            self.assertEqual(ctx.exception.reason_code, 'PROJECT_PATH_DENIED')
            self.assertNotIn(str(real_root), str(ctx.exception))


if __name__ == '__main__':
    unittest.main()
