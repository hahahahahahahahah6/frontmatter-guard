"""Regression tests for parser and CLI input edge cases."""
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

from frontmatter_guard.cli import main
from frontmatter_guard.schema import extract_md_frontmatter, lint_frontmatter, parse_yaml_subset


class RobustnessTest(unittest.TestCase):
    def cli(self, args, stdin=''):
        out, err = io.StringIO(), io.StringIO()
        with patch('sys.stdin', io.StringIO(stdin)), redirect_stdout(out), redirect_stderr(err):
            code = main(['check'] + args)
        return code, out.getvalue(), err.getvalue()

    def test_bom_frontmatter(self):
        self.assertEqual(extract_md_frontmatter('\ufeff---\nname: x\ndescription: d\n---')[0]['name'], 'x')

    def test_bom_json(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, 'plugin.json')
            with open(p, 'w', encoding='utf-8') as f:
                f.write('\ufeff{"name":"x","description":"d"}')
            code, out, _ = self.cli([p])
            self.assertEqual(code, 0, out)

    def test_comments(self):
        data, _, warnings = parse_yaml_subset('name: x # c\ndescription: C# rocks\na: "a # b"\nb: "x" # c\nkeywords:\n - Read # c')
        self.assertEqual([data[k] for k in ('name', 'description', 'a', 'b', 'keywords')], ['x', 'C# rocks', 'a # b', 'x', ['Read']])
        self.assertEqual(warnings, [])

    def test_same_indent_sequence(self):
        data, _, warnings = parse_yaml_subset('allowed-tools:\n- Read\n- Grep\nname: x\nhooks:\n  PreToolUse:\n  - matcher: Bash\n    hooks:\n      - type: command\n')
        self.assertEqual(data['allowed-tools'], ['Read', 'Grep'])
        self.assertEqual(data['name'], 'x')
        self.assertEqual(data['hooks']['PreToolUse'][0]['hooks'][0]['type'], 'command')
        self.assertEqual(warnings, [])

    def test_escapes(self):
        data, _, _ = parse_yaml_subset('name: "é \\" \\\\ \\n \\t \\z"\ndescription: \'it\'\'s fine\'')
        self.assertEqual(data['name'], 'é " \\ \n \t \\z')
        self.assertEqual(data['description'], "it's fine")

    def test_block_scalars(self):
        data, _, warnings = parse_yaml_subset('description: |\n  one\n\n  two\nname: >-\n  one\n  next\n\n  two\n')
        self.assertEqual(data['description'], 'one\n\ntwo')
        self.assertEqual(data['name'], 'one next\ntwo')
        self.assertEqual(warnings, [])

    def test_plain_continuation(self):
        data, _, warnings = parse_yaml_subset('description: first part\n  second part\nname: x\n')
        self.assertEqual(data, {'description': 'first part second part', 'name': 'x'})
        self.assertEqual(warnings, [])

    def test_whitespace_required(self):
        findings = lint_frontmatter({'name': '  ', 'description': '\t'}, {}, 'x')
        self.assertEqual([f['rule'] for f in findings], ['missing-required', 'missing-required'])

    def test_hook_event_types(self):
        for hooks in ({'PreToolUse': 'run.sh'}, [{'PreToolUse': {}}]):
            findings = lint_frontmatter({'name': 'x', 'description': 'd', 'hooks': hooks}, {}, 'x')
            self.assertTrue(any(f['rule'] == 'bad-type' and 'PreToolUse' in f['message'] for f in findings))
        self.assertEqual(lint_frontmatter({'name': 'x', 'description': 'd', 'hooks': {'PreToolUse': []}}, {}, 'x'), [])

    def test_markdown_and_skill_case(self):
        with tempfile.TemporaryDirectory() as d:
            for name in ('skill.md', 'SKILL.MD', 'skill.markdown'):
                with open(os.path.join(d, name), 'w') as f:
                    f.write('no frontmatter')
            code, out, _ = self.cli([d, '--format', 'json'])
            report = json.loads(out)
            self.assertEqual(code, 0)
            self.assertEqual(report['summary']['files'], 3)
            self.assertEqual(len(report['findings']), 3)

    def test_deduplication(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, 'x.md')
            with open(p, 'w') as f:
                f.write('---\nname: x\ndescription: d\n---')
            link = os.path.join(d, 'link.md')
            os.symlink(p, link)
            _, out, _ = self.cli([p, d, link, '--format', 'json'])
            self.assertEqual(json.loads(out)['files'], [p])

    def test_empty_scan(self):
        with tempfile.TemporaryDirectory() as d:
            for fmt in ('text', 'json'):
                code, out, err = self.cli([d, '--format', fmt])
                self.assertEqual(code, 2)
                self.assertIn('no scannable files', err)
                self.assertTrue(out)
                if fmt == 'json':
                    self.assertEqual(json.loads(out)['summary']['files'], 0)

    def test_stdin(self):
        code, out, _ = self.cli(['-', '-', '--format', 'json'], '\ufeff  {"name":"x","description":"d"}')
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)['files'], ['<stdin>'])
        _, out, _ = self.cli(['-', '--format', 'json'], 'body')
        self.assertEqual(json.loads(out)['findings'][0]['rule'], 'no-frontmatter')
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, 'x.md')
            with open(p, 'w') as f:
                f.write('body')
            _, out, _ = self.cli([p, '-', '--format', 'json'], '---\nname: x\ndescription: d\n---')
            self.assertEqual(json.loads(out)['files'], [p, '<stdin>'])

    def test_unsupported_extension(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, 'notes.txt')
            open(p, 'w').close()
            code, out, err = self.cli([p])
            self.assertEqual(code, 2)
            self.assertIn(p, err)
            self.assertEqual(out, '')

    def test_json_key_line(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, 'plugin.json')
            with open(p, 'w') as f:
                f.write('{\n "name": "x",\n "description": "d",\n "effort": "high"\n}')
            _, out, _ = self.cli([p, '--format', 'json'])
            self.assertEqual(json.loads(out)['findings'][0]['line'], 4)


class CommentEdgeTest(unittest.TestCase):
    def test_apostrophe_does_not_swallow_comment(self):
        data, _, warnings = parse_yaml_subset(
            "description: don't stop # comment\nname: x")
        self.assertEqual(data["description"], "don't stop")
        self.assertEqual(warnings, [])

    def test_comment_after_empty_value_keeps_nested_block(self):
        data, _, warnings = parse_yaml_subset(
            "allowed-tools: # tools\n  - Read\nhooks: # h\n"
            "  PreToolUse: []\nname: x")
        self.assertEqual(data["allowed-tools"], ["Read"])
        self.assertEqual(data["hooks"], {"PreToolUse": []})
        self.assertEqual(warnings, [])

    def test_comment_after_block_scalar_header(self):
        data, _, warnings = parse_yaml_subset(
            "description: > # folded\n  one\n  two\nname: x")
        self.assertEqual(data["description"], "one two")
        self.assertEqual(warnings, [])
