"""Testes de guarda estrutural e integridade histórica do repositório UDH."""
import hashlib
import os
from pathlib import Path
import re
import stat
import tomllib
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]

ALLOWED_ROOT_ENTRIES = frozenset({
    'README.md',
    'AGENTS.md',
    'STATE.md',
    'MEMORY.md',
    'pyproject.toml',
    '.gitignore',
    '.gitattributes',
    'bin',
    'udh',
    'runtime',
    'scripts',
    'tests',
    'openspec',
    'docs',
    'bootstrap',
    'frontend',
    'contracts',
})

REQUIRED_ROOT_ENTRIES = ALLOWED_ROOT_ENTRIES - {'frontend', 'contracts'}

PRESERVED_SHA256 = {
    'docs/architecture/Universal-Dev-Harness-v2_5-BASELINE-NORMATIVO-CONSOLIDADO-FINAL.md': (
        '7bd379de9d71787d53327f7695ccdc37f3f1d5368cb654dc7a5bbb2f8419b282'
    ),
    'docs/legacy/relatorio.md': (
        '5743b10d14f5373d5a9b328cde171434477fb5f191eebd75e195a136abe45b19'
    ),
    'docs/legacy/SPIKE-SLICE0-PERGUNTAS.md': (
        'b4bec3ff4883682c4b49b786be5d9cbeaac6d88ff898c1e4b82ee88de196a070'
    ),
    'docs/legacy/SPIKE-SLICE0-RESULTADOS.md': (
        '745ceb3f951be75212520bed64417c42917bd90b9618abdd1937936171bd87a1'
    ),
}

ACTIVE_DOC_PATHS = (
    'README.md',
    'AGENTS.md',
    'STATE.md',
    'MEMORY.md',
    'openspec/project.md',
    'docs/architecture/REPO-STRUCTURE.md',
    'docs/legacy/README.md',
)

_FENCED_CODE_RE = re.compile(r'^```.*?^```', re.DOTALL | re.MULTILINE)
_MARKDOWN_LINK_RE = re.compile(r'\[[^\]]+\]\(([^)\s]+)(?:\s+"[^"]*")?\)')


class RepoStructureTests(unittest.TestCase):
    def test_root_directory_allowlist(self):
        ignored = {'.git', '__pycache__'}
        entries = {p.name for p in REPO_ROOT.iterdir() if p.name not in ignored}
        unexpected = sorted(entries - ALLOWED_ROOT_ENTRIES)
        missing = sorted(REQUIRED_ROOT_ENTRIES - entries)
        self.assertEqual(unexpected, [], f'Entradas inesperadas na raiz: {unexpected}')
        self.assertEqual(missing, [], f'Entradas obrigatórias ausentes na raiz: {missing}')

    def test_udh_package_contains_only_regular_py_files(self):
        udh_dir = REPO_ROOT / 'udh'
        self.assertTrue(udh_dir.is_dir())
        py_files = []
        for current, dirnames, filenames in os.walk(udh_dir, topdown=True, followlinks=False):
            current_path = Path(current)
            kept_dirs = []
            for dname in dirnames:
                if dname == '__pycache__':
                    continue
                dst = os.lstat(current_path / dname)
                self.assertFalse(stat.S_ISLNK(dst.st_mode), f'Symlink proibido em {current_path / dname}')
                self.assertTrue(stat.S_ISDIR(dst.st_mode), f'Diretório inválido em {current_path / dname}')
                kept_dirs.append(dname)
            dirnames[:] = kept_dirs
            for fname in filenames:
                fpath = current_path / fname
                fst = os.lstat(fpath)
                self.assertFalse(stat.S_ISLNK(fst.st_mode), f'Symlink proibido em {fpath}')
                self.assertTrue(stat.S_ISREG(fst.st_mode), f'Arquivo não regular proibido em {fpath}')
                self.assertTrue(fname.endswith('.py'), f'Arquivo não-.py proibido sob udh/: {fpath}')
                py_files.append(fpath)
        self.assertGreater(len(py_files), 0)

    def test_udh_top_level_allowlist(self):
        udh_dir = REPO_ROOT / 'udh'
        expected_files = {'__init__.py', '__main__.py', 'app.py', 'operator.py'}
        expected_subpackages = {
            'core', 'discovery', 'planning', 'execution', 'adapters',
            'dependencies', 'delivery', 'knowledge', 'web',
        }
        top_files = set()
        top_dirs = set()
        for entry in udh_dir.iterdir():
            if entry.name == '__pycache__':
                continue
            st = os.lstat(entry)
            self.assertFalse(stat.S_ISLNK(st.st_mode), f'Symlink proibido em {entry}')
            if stat.S_ISDIR(st.st_mode):
                top_dirs.add(entry.name)
            elif stat.S_ISREG(st.st_mode):
                top_files.add(entry.name)
            else:
                self.fail(f'Entrada especial proibida em {entry}')
        self.assertEqual(top_files, expected_files)
        self.assertEqual(top_dirs, expected_subpackages)
        for pkg in sorted(expected_subpackages):
            init_file = udh_dir / pkg / '__init__.py'
            st_init = os.lstat(init_file)
            self.assertFalse(stat.S_ISLNK(st_init.st_mode), f'Symlink proibido em {init_file}')
            self.assertTrue(stat.S_ISREG(st_init.st_mode), f'__init__.py ausente ou inválido em {pkg}')
        web_main = udh_dir / 'web' / '__main__.py'
        st_web_main = os.lstat(web_main)
        self.assertFalse(stat.S_ISLNK(st_web_main.st_mode))
        self.assertTrue(stat.S_ISREG(st_web_main.st_mode))

    def test_required_app_files_and_legacy_archive_exist(self):
        required_files = (
            'pyproject.toml',
            'bin/udh',
            'udh/app.py',
            'scripts/dev.py',
            'docs/architecture/REPO-STRUCTURE.md',
            'docs/legacy/README.md',
            'docs/architecture/Universal-Dev-Harness-v2_5-BASELINE-NORMATIVO-CONSOLIDADO-FINAL.md',
            'docs/architecture/UDH-v2.5-ARQUITETURA-CONSOLIDADA-v2.5.1.md',
            'docs/legacy/relatorio.md',
            'docs/legacy/SPIKE-SLICE0-PERGUNTAS.md',
            'docs/legacy/SPIKE-SLICE0-RESULTADOS.md',
        )
        for rel in required_files:
            path = REPO_ROOT / rel
            self.assertTrue(path.is_file(), f'Arquivo obrigatório ausente: {rel}')
        if os.name == 'posix':
            self.assertTrue(os.access(REPO_ROOT / 'bin/udh', os.X_OK), 'bin/udh deve ser executável')
        self.assertTrue((REPO_ROOT / 'docs/legacy/spike-slice0').is_dir())
        self.assertFalse((REPO_ROOT / 'spike').exists(), 'Diretório legado spike/ não deve permanecer na raiz')

    def test_preserved_historical_hashes(self):
        for rel, expected_digest in PRESERVED_SHA256.items():
            path = REPO_ROOT / rel
            self.assertTrue(path.is_file(), f'Arquivo histórico ausente: {rel}')
            actual = hashlib.sha256(path.read_bytes()).hexdigest()
            self.assertEqual(actual, expected_digest, f'SHA-256 divergente para {rel}')

    def test_pyproject_toml_is_valid_stdlib_only(self):
        data = tomllib.loads((REPO_ROOT / 'pyproject.toml').read_text(encoding='utf-8'))
        project = data.get('project', {})
        self.assertEqual(project.get('name'), 'universal-dev-harness')
        self.assertEqual(project.get('dependencies'), [])
        self.assertEqual(project.get('scripts', {}).get('udh'), 'udh.app:main')

    def test_active_docs_have_no_broken_local_markdown_links(self):
        broken = []
        for rel in ACTIVE_DOC_PATHS:
            doc_path = REPO_ROOT / rel
            self.assertTrue(doc_path.is_file(), f'Documento ativo ausente: {rel}')
            content = _FENCED_CODE_RE.sub('', doc_path.read_text(encoding='utf-8'))
            for target in _MARKDOWN_LINK_RE.findall(content):
                if target.startswith(('http://', 'https://', 'mailto:', '#')):
                    continue
                clean_target = target.split('#', 1)[0].split('?', 1)[0]
                if not clean_target:
                    continue
                resolved = (doc_path.parent / clean_target).resolve()
                if not resolved.exists():
                    broken.append((rel, target))
        self.assertEqual(broken, [], f'Links Markdown locais quebrados: {broken}')


if __name__ == '__main__':
    unittest.main()
