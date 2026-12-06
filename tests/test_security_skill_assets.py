import ast
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest


CHANGE = Path(__file__).resolve().parents[1] / 'openspec/changes/docs-and-authorized-skills'
SKILL = CHANGE / 'skills/security-best-practices'
DELTA = CHANGE / 't4-security-skill-and-review-context.md'


class SecuritySkillAssetTests(unittest.TestCase):
    def test_all_vendored_markdown_matches_approved_manifest(self):
        rows = re.findall(
            r'^\| `([a-zA-Z./-]+\.md)` \| ([0-9.]+) \| `([0-9a-f]{64})` \|$',
            DELTA.read_text(encoding='utf-8'), re.MULTILINE,
        )
        self.assertEqual(len(rows), 13)
        self.assertEqual(len({name for name, _, _ in rows}), len(rows))
        self.assertEqual({path.relative_to(SKILL).as_posix() for path in SKILL.rglob('*') if not path.is_dir()},
                         {name for name, _, _ in rows})
        for name, size, digest in rows:
            with self.subTest(name=name):
                path = SKILL / name
                self.assertFalse(path.is_symlink())
                raw = path.read_bytes()
                self.assertNotIn(b'\r', raw)
                self.assertEqual((len(raw), sha256(raw).hexdigest()), (int(size.replace('.', '')), digest))
                self.assertNotIn('tools/dev.py loop', raw.decode('utf-8'))
        instructions = (SKILL / 'SKILL.md').read_text(encoding='utf-8')
        self.assertIn('`openspec/project.md`', instructions)
        self.assertNotIn('openspec/config.yaml', instructions)
        backend = (SKILL / 'references/python-general-backend-security.md').read_text(encoding='utf-8')
        self.assertIn('["ping", "-c", "1", host]', backend)
        self.assertNotIn('ping -n', backend)
        self.assertNotIn('"ping", "-n"', backend)

    @unittest.skipUnless(shutil.which('node'), 'Node local indisponível para verificação offline')
    def test_validated_url_is_delivered_as_absolute_destination(self):
        content = (SKILL / 'references/javascript-general-web-frontend-security.md').read_text(encoding='utf-8')
        blocks = re.findall(r'### Better\n\n```javascript\n(.*?)\n```', content, re.DOTALL)
        snippet, = [block for block in blocks if block.startswith('const raw = new URLSearchParams')]
        self.assertEqual(snippet.splitlines(), [
            'const raw = new URLSearchParams(location.search).get("next") || "/";',
            'const url = new URL(raw, location.origin);',
            'if (url.origin !== location.origin || url.protocol !== location.protocol) throw new Error("invalid redirect");',
            'window.location.assign(url.href);',
        ])
        script = """
const origin = 'https://example.test';
const assigned = [];
const location = { origin, protocol: 'https:', search: new URLSearchParams({next: process.argv[1]}) };
const window = { location: { assign: value => assigned.push(value) } };
try {
""" + snippet + """
    process.stdout.write(JSON.stringify(assigned));
} catch (error) {
    if (error.message !== 'invalid redirect' || assigned.length !== 0) throw error;
    process.stdout.write(JSON.stringify(assigned));
}
"""
        for requested, expected in (
            ('https://other.test/', []),
            ('//other.test/', []),
            ('/local?item=1#section', ['https://example.test/local?item=1#section']),
            ('https://example.test//nested/path', ['https://example.test//nested/path']),
        ):
            with self.subTest(requested=requested):
                output = subprocess.run(['node', '-e', script, requested], capture_output=True,
                                        text=True, timeout=10, check=True)
                self.assertEqual(json.loads(output.stdout), expected)

    def test_both_python_examples_check_path_components(self):
        for filename, path_name, root_name in (
            ('python-flask-web-server-security.md', 'target', 'UPLOAD_ROOT'),
            ('python-data-science-security.md', 'model_path', 'TRUSTED_MODEL_DIR'),
        ):
            with self.subTest(filename=filename), tempfile.TemporaryDirectory() as tmp:
                content = (SKILL / 'references' / filename).read_text(encoding='utf-8')
                line, = re.findall(r'^if not (.+\.is_relative_to\(.+\)):$', content, re.MULTILINE)
                expression = ast.parse(line, mode='eval').body
                self.assertEqual(ast.dump(expression),
                                 ast.dump(ast.parse(f'{path_name}.is_relative_to({root_name})', mode='eval').body))
                root = Path(tmp).resolve() / 'allowed'
                root.mkdir()
                sibling = root.with_name('allowed-sibling')
                sibling.mkdir()
                contains = getattr(Path, expression.func.attr)
                self.assertTrue(contains((root / 'sample').resolve(), root))
                self.assertFalse(contains((sibling / 'sample').resolve(), root))
