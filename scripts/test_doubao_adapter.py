#!/usr/bin/env python3
"""Verify Doubao adapter input/session/evidence boundaries with a fake provider."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class DoubaoAdapterTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='slashie-adapter-')
        self.addCleanup(temporary.cleanup)
        self.work = Path(temporary.name)
        self.marker = self.work / 'doubao-session.json'
        self.evidence = self.work / 'doubao-turns.jsonl'
        self.calls = self.work / 'provider-calls.jsonl'
        fake = self.work / 'provider'
        fake.write_text(
            '#!/usr/bin/env python3\n'
            'import json, sys\n'
            'from pathlib import Path\n'
            'argv = sys.argv[1:]\n'
            'assert sys.stdin.read() == "", "Provider stdin must be closed"\n'
            'with Path(__file__).with_name("provider-calls.jsonl").open("a") as stream:\n'
            '    stream.write(json.dumps(argv) + "\\n")\n'
            'session = argv[argv.index("--resume") + 1] if "--resume" in argv else "synthetic_session"\n'
            'print(json.dumps({"subtype": "success", "session_id": session,\n'
            '                  "result": {"content": json.dumps(argv)}}))\n'
        )
        fake.chmod(0o700)
        # Never inherit model selection, continuation, or evidence opt-in.
        self.env = {
            key: value for key, value in os.environ.items()
            if not key.startswith(('DOUBAO_', 'SLASHIE_'))
        }
        self.env.update(DOUBAO_CLI=str(fake), SLASHIE_SESSION_DIR=str(self.work),
                        SLASHIE_ARGS='args only',
                        SLASHIE_PROMPT='default\nrequest\nlink: https://example.test/source')

    def invoke(self):
        return subprocess.run(
            [sys.executable, str(Path(__file__).with_name('doubao_session.py'))],
            env=self.env, input='Synthetic harness stdin must not reach provider.',
            capture_output=True, text=True, timeout=5,
        )

    def run_turn(self, prompt, model=None):
        previous_calls = self.calls.read_text().splitlines() if self.calls.exists() else []
        saved_session = (json.loads(self.marker.read_text())['session_id']
                         if self.env.get('SLASHIE_CONTINUE') == '1' else 'synthetic_session')
        result = self.invoke()
        self.assertEqual(result.returncode, 0, result.stderr)
        argv = json.loads(result.stdout)
        self.assertEqual(argv[argv.index('-p') + 1], prompt)
        self.assertEqual(argv[argv.index('-C') + 1], str(self.work))
        self.assertEqual(argv[argv.index('--output-format') + 1], 'json')
        if model is None:
            self.assertNotIn('--model', argv)
        else:
            self.assertEqual(argv.count('--model'), 1)
            self.assertEqual(argv[argv.index('--model') + 1], model)
        if self.env.get('SLASHIE_CONTINUE') == '1':
            self.assertEqual(argv.count('--resume'), 1)
            self.assertEqual(argv[argv.index('--resume') + 1], saved_session)
        else:
            self.assertNotIn('--resume', argv)
        self.assertNotIn('--continue', argv)
        current_calls = self.calls.read_text().splitlines()
        self.assertEqual(current_calls[:-1], previous_calls)
        self.assertEqual(json.loads(current_calls[-1]), argv)
        self.assertEqual(json.loads(self.marker.read_text()), {'session_id': saved_session})
        self.assertEqual(self.marker.stat().st_mode & 0o777, 0o600)
        if self.env.get('SLASHIE_RECORD_TURNS') != '1':
            self.assertFalse(self.evidence.exists(), 'Default mode must not store prompt/answer')
        return argv

    def assert_rejected(self, diagnostic):
        paths = (self.calls, self.marker, self.evidence)
        before = {path: (path.read_bytes(), path.stat().st_mtime_ns, path.stat().st_mode)
                  if path.exists() else None for path in paths}
        result = self.invoke()
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn(diagnostic, result.stderr)
        self.assertEqual(result.stdout, '')
        after = {path: (path.read_bytes(), path.stat().st_mtime_ns, path.stat().st_mode)
                 if path.exists() else None for path in paths}
        self.assertEqual(after, before, 'Rejected input must not call provider or change saved state')
        self.assertFalse(self.marker.with_suffix('.tmp').exists())

    def seed_resume(self):
        # Deliberately not the fake provider's first-turn ID or a global latest ID.
        self.marker.write_text('{"session_id": "synthetic:Exact-Case/007"}\n')
        self.marker.chmod(0o600)
        self.env['SLASHIE_CONTINUE'] = '1'

    def test_existing_prompt_permission_privacy_and_evidence(self):
        argv = self.run_turn(self.env['SLASHIE_PROMPT'])
        self.assertNotIn('--permission-mode', argv)
        for mode in ('ask_always', 'ask_risky', 'always_allow'):
            with self.subTest(mode=mode):
                self.env['DOUBAO_PERMISSION_MODE'] = mode
                argv = self.run_turn(self.env['SLASHIE_PROMPT'])
                self.assertEqual(argv[argv.index('--permission-mode') + 1], mode)
        self.env['DOUBAO_PERMISSION_MODE'] = 'not-a-mode'
        self.assert_rejected('Invalid')
        self.env.pop('DOUBAO_PERMISSION_MODE')
        self.env.update(SLASHIE_CONTINUE='1', SLASHIE_RECORD_TURNS='1',
                        SLASHIE_ID='synthetic_source')
        argv = self.run_turn(self.env['SLASHIE_PROMPT'])
        records = [json.loads(line) for line in self.evidence.read_text().splitlines()]
        self.assertEqual(records, [{
            'source_id': 'synthetic_source', 'continuing': True,
            'session_id': 'synthetic_session', 'prompt': self.env['SLASHIE_PROMPT'],
            'answer': json.dumps(argv),
        }])
        self.assertEqual(self.evidence.stat().st_mode & 0o777, 0o600)

    def test_env_model_first_and_exact_resumed_turns(self):
        for model in ('DeepSeek V4.1 Flash', 'GPT 6.2 Sol'):
            with self.subTest(model=model):
                self.env.pop('SLASHIE_CONTINUE', None)
                self.env['DOUBAO_MODEL'] = model
                self.run_turn(self.env['SLASHIE_PROMPT'], model)
                self.seed_resume()
                self.run_turn(self.env['SLASHIE_PROMPT'], model)

    def test_unset_empty_and_whitespace_model_preserve_cli_default(self):
        for value in (None, '', ' \t\n '):
            for continuing in (False, True):
                with self.subTest(value=value, continuing=continuing):
                    self.env.pop('DOUBAO_MODEL', None)
                    self.env.pop('SLASHIE_CONTINUE', None)
                    if value is not None:
                        self.env['DOUBAO_MODEL'] = value
                    if continuing:
                        self.seed_resume()
                    self.run_turn(self.env['SLASHIE_PROMPT'])

    def test_leading_quoted_names_override_env_for_only_one_call(self):
        for control, model in (
            ('--model "DeepSeek V4.1 Flash"', 'DeepSeek V4.1 Flash'),
            ('--model="GPT 6.2 Sol"', 'GPT 6.2 Sol'),
            ("--model 'DeepSeek V4.1 Flash'", 'DeepSeek V4.1 Flash'),
            ("--model='GPT 6.2 Sol'", 'GPT 6.2 Sol'),
            ('--model synthetic_model_id', 'synthetic_model_id'),
            ('--model=synthetic_model_id', 'synthetic_model_id'),
        ):
            for continuing in (False, True):
                with self.subTest(control=control, continuing=continuing):
                    self.env.pop('SLASHIE_CONTINUE', None)
                    if continuing:
                        self.seed_resume()
                    self.env['DOUBAO_MODEL'] = 'Environment Default Name'
                    request = 'Keep "these quotes",  spacing,\nsecond line and # literal text.'
                    raw = control + ' ' + request
                    preamble = 'Office instructions.\n\n'
                    source = '\n\nsource: https://example.test/message?literal=--model\n'
                    self.env.update(SLASHIE_ARGS=raw, SLASHIE_PROMPT=preamble + raw + source)
                    self.run_turn((preamble + request + source).strip(), model)
                    self.env.update(SLASHIE_ARGS='Next request',
                                    SLASHIE_PROMPT='Next request\n\nsource: https://example.test/next')
                    self.env['SLASHIE_CONTINUE'] = '1'
                    self.run_turn(self.env['SLASHIE_PROMPT'], 'Environment Default Name')

    def test_only_leading_unquoted_option_selects_model(self):
        examples = (
            'Explain --model "DeepSeek V4.1 Flash" without changing anything.',
            'Ordinary prose\n--model="GPT 6.2 Sol"',
            '"--model" "DeepSeek V4.1 Flash" is a quoted example.',
            "'--model=GPT 6.2 Sol' is a quoted example.",
            'Finish this task --model "DeepSeek V4.1 Flash"',
            '--modelled is an ordinary word',
            '--model-name is not a selection',
            'Keep an unmatched "quote and --model literal',
            "Keep an unmatched 'quote and --model=literal",
        )
        for model in (None, 'Environment Default Name'):
            for raw in examples:
                with self.subTest(raw=raw, model=model):
                    self.env.pop('DOUBAO_MODEL', None)
                    if model is not None:
                        self.env['DOUBAO_MODEL'] = model
                    combined = '--model "Preamble Example"\n' + raw + '\nsource: --model=SourceExample'
                    self.env.update(SLASHIE_ARGS=raw, SLASHIE_PROMPT=combined)
                    self.run_turn(combined, model)

    def test_combined_prompt_without_raw_args_never_selects_model(self):
        for raw in (None, ''):
            with self.subTest(raw=raw):
                self.env.pop('SLASHIE_ARGS', None)
                if raw is not None:
                    self.env['SLASHIE_ARGS'] = raw
                self.env['SLASHIE_PROMPT'] = '--model "Preamble Example"\nOffice instructions.\nsource: link'
                self.run_turn(self.env['SLASHIE_PROMPT'])

    def test_args_fallback_preserves_literal_prompt_quotes(self):
        for combined in (None, ''):
            for raw, model, request in (
                ('Ordinary unmatched "quote', None, 'Ordinary unmatched "quote'),
                ('--model "DeepSeek V4.1 Flash" Keep an unmatched "quote',
                 'DeepSeek V4.1 Flash', 'Keep an unmatched "quote'),
                ('--model="GPT 6.2 Sol" Keep an unmatched \'quote',
                 'GPT 6.2 Sol', 'Keep an unmatched \'quote'),
            ):
                with self.subTest(combined=combined, raw=raw):
                    self.env.pop('SLASHIE_PROMPT', None)
                    if combined is not None:
                        self.env['SLASHIE_PROMPT'] = combined
                    self.env['SLASHIE_ARGS'] = raw
                    self.run_turn(request, model)

    def test_separator_makes_model_flags_and_quotes_literal(self):
        for control, model in (
            ('--', 'Environment Default Name'),
            ('--model "DeepSeek V4.1 Flash" --', 'DeepSeek V4.1 Flash'),
            ('--model="GPT 6.2 Sol" --', 'GPT 6.2 Sol'),
        ):
            for request in ('--model "Literal Name" explain this', 'Keep an unmatched "quote',
                            '--model=Literal --model AnotherName', '-- a literal separator'):
                with self.subTest(control=control, request=request):
                    self.env['DOUBAO_MODEL'] = 'Environment Default Name'
                    raw = control + ' ' + request
                    combined = 'Preamble.\n' + raw + '\n\nsource: https://example.test/source'
                    self.env.update(SLASHIE_ARGS=raw, SLASHIE_PROMPT=combined)
                    self.run_turn('Preamble.\n' + request + '\n\nsource: https://example.test/source',
                                  model)

    def test_exact_occurrence_preserves_preamble_source_and_multiline_content(self):
        request = 'Keep  spacing.\n\nLiteral --model "DeepSeek V4.1 Flash"\nKeep an unmatched "quote'
        raw = '--model="GPT 6.2 Sol" -- ' + request
        preamble = '--model "DeepSeek V4.1 Flash"\nExample: --model="GPT 6.2 Sol"\n\n'
        source = '\n\nsource: https://example.test/source\nExample: --model="GPT 6.2 Sol"'
        self.env.update(SLASHIE_ARGS=raw, SLASHIE_PROMPT=preamble + raw + source)
        self.run_turn(preamble + request + source, 'GPT 6.2 Sol')

    def test_whitespace_before_controls_does_not_break_exact_raw_match(self):
        raw = ' \t--model "DeepSeek V4.1 Flash" Keep\nmultiline content'
        self.env.update(SLASHIE_ARGS=raw, SLASHIE_PROMPT=raw + '\n\nsource: link')
        self.run_turn('Keep\nmultiline content\n\nsource: link', 'DeepSeek V4.1 Flash')

    def test_invalid_controls_fail_before_provider_and_preserve_resume_and_evidence(self):
        self.seed_resume()
        self.env['SLASHIE_RECORD_TURNS'] = '1'
        self.env['DOUBAO_MODEL'] = 'Environment Default Name'
        self.run_turn(self.env['SLASHIE_PROMPT'], 'Environment Default Name')
        invalid = (
            '--model', '--model=', '--model "" request', "--model='' request",
            '--model " \t " request', '--model=" " request',
            '--model -- request', '--model -x request', '--model=--flag request',
            '--model="-flag name" request', '--model --model OtherName request',
            '--model "DeepSeek V4.1 Flash"', '--model="GPT 6.2 Sol" \n\t',
            '--model "DeepSeek V4.1 Flash" --', '--', '-- \n\t',
            '--model "DeepSeek V4.1 Flash" --model OtherName request',
            '--model="GPT 6.2 Sol" --model=OtherName request',
            '--model "DeepSeek V4.1 Flash', '--model="GPT 6.2 Sol',
        )
        for raw in invalid:
            with self.subTest(raw=raw):
                self.env.update(SLASHIE_ARGS=raw,
                                SLASHIE_PROMPT='Preamble.\n' + raw + '\n\nsource: link')
                self.assert_rejected('Invalid')

    def test_controls_require_exactly_one_raw_occurrence_in_combined_prompt(self):
        self.seed_resume()
        for raw in ('--model "DeepSeek V4.1 Flash" Do the task', '-- Do the task'):
            for combined in (
                'Preamble.\nDo the task\n\nsource: link',
                'Preamble.\n' + raw + '\n\nsource repeats: ' + raw,
                'Preamble.\n' + raw.replace('Do the task', 'Do  the task') + '\nsource: link',
            ):
                with self.subTest(raw=raw, combined=combined):
                    self.env.update(SLASHIE_ARGS=raw, SLASHIE_PROMPT=combined)
                    self.assert_rejected('exactly once')

    def test_rejected_first_turn_does_not_create_resume_marker(self):
        self.env.update(SLASHIE_ARGS='--model "" request', SLASHIE_PROMPT='--model "" request')
        self.assert_rejected('Invalid')


if __name__ == '__main__':
    unittest.main()
