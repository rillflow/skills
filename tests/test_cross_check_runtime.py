import importlib.util
import json
import signal
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
SCRIPTS = Path(__file__).resolve().parents[1] / 'skills/cross-check/scripts'
sys.path.insert(0, str(SCRIPTS))
import run_cli
from claude_events import read_claude

class RuntimeFailureTest(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / 'prompt').write_text('synthetic')
        self.args = SimpleNamespace(command=['synthetic'], cwd=str(self.root), timeout=0, stdin=str(self.root / 'prompt'), stdout=str(self.root / 'out'), stderr=str(self.root / 'err'))

    def child(self, wait_error=None):
        child = SimpleNamespace(pid=424242, returncode=None)
        child.poll = lambda : None

        def kill():
            child.returncode = -signal.SIGKILL

        def wait(timeout):
            if wait_error:
                raise wait_error
            child.returncode = -signal.SIGKILL
            return child.returncode
        child.kill = kill
        child.wait = wait
        return child

    def test_group_denial_preserves_timeout_and_reaps_only_owned_child(self):
        child = self.child()
        with patch.object(run_cli.subprocess, 'Popen', return_value=child), patch.object(run_cli.os, 'killpg', side_effect=PermissionError(1, 'synthetic denial')), patch.object(run_cli, 'TERM_GRACE_SEC', 0):
            result = run_cli.run_once(self.args)
        self.assertEqual((result['exit_code'], result['timeout']), (124, True))
        self.assertTrue(result['process_reaped'])
        self.assertIsNone(result['group_cleanup_complete'])
        self.assertEqual(result['pid'], result['pgid'])
        self.assertIn('killpg', [e['operation'] for e in result['cleanup_errors']])
        self.assertEqual(child.returncode, -signal.SIGKILL)
        json.dumps(result)

    def test_group_already_absent_is_not_cleanup_failure(self):
        with patch.object(run_cli.subprocess, 'Popen', return_value=self.child()), patch.object(run_cli.os, 'killpg', side_effect=ProcessLookupError()), patch.object(run_cli, 'TERM_GRACE_SEC', 0):
            result = run_cli.run_once(self.args)
        self.assertTrue(result['timeout'])
        self.assertTrue(result['group_cleanup_complete'])
        self.assertEqual(result['cleanup_errors'], [])

    def test_failed_wait_is_bounded_and_preserves_unreaped_state(self):
        child = self.child(subprocess.TimeoutExpired('synthetic', 2))
        with patch.object(run_cli.subprocess, 'Popen', return_value=child), patch.object(run_cli.os, 'killpg', side_effect=PermissionError(1, 'synthetic denial')), patch.object(run_cli, 'TERM_GRACE_SEC', 0):
            result = run_cli.run_once(self.args)
        self.assertFalse(result['process_reaped'])
        self.assertTrue(result['timeout'])
        self.assertIn('wait_direct_child', [e['operation'] for e in result['cleanup_errors']])

    def test_input_open_failure_still_returns_serializable_result(self):
        self.args.stdin = str(self.root / 'missing')
        result = run_cli.run_once(self.args)
        self.assertEqual(result['exit_code'], 1)
        self.assertIsNone(result['pid'])
        self.assertIn('FileNotFoundError', result['runner_error'])
        json.dumps(result)

class ClaudeEventsTest(unittest.TestCase):

    def fixture(self):
        path = Path(__file__).parent / 'fixtures/claude-session-quota.jsonl'
        return [json.loads(line) for line in path.read_text().splitlines()]

    def test_observed_sdk_quota_fixture_and_disabled_extra_usage(self):
        parsed = self.parse(self.fixture())
        self.assertTrue(parsed['valid'])
        self.assertEqual(parsed['error_kind'], 'usage_limit_reached')
        self.assertEqual(parsed['error_status'], 429)
        self.assertEqual(parsed['error_origin'], 'first_party')
        for changes in ({'overageDisabledReason': 'org_level_disabled_until'}, {'overageDisabledReason': 'spend_cap_reached'}, {'overageDisabledReason': 'user_consent_required'}, {'overageStatus': 'allowed'}, {'isUsingOverage': True}, {'limitScope': 'organization'}):
            with self.subTest(changes=changes):
                events = self.fixture()
                events[0]['api_error_params']['rate_limit_info'].update(changes)

    def test_sdk_aliases_match_and_conflicts_fail_closed(self):
        pairs = (('api_error', 'api_error_kind'), ('api_error', 'apiError'), ('api_error_params', 'apiErrorParams'), ('is_api_error_message', 'isApiErrorMessage'))
        for (primary, alias) in pairs:
            events = self.fixture()
            events[0][alias] = events[0][primary]
            self.assertTrue(self.parse(events)['valid'])
            for conflict in ('conflict', {}, False, 1):
                with self.subTest(alias=alias, conflict=conflict):
                    events = self.fixture()
                    events[0][alias] = conflict
                    parsed = self.parse(events)
                    self.assertFalse(parsed['valid'])

    def test_conflicting_failure_fields_across_events_fail_closed(self):
        fields = {'api_error': 'authentication_failed', 'api_error_status': 401, 'api_error_origin': 'third_party', 'is_api_error_message': False, 'api_error_params': {'rate_limit_info': {'status': 'allowed'}}}
        for (field, conflict) in fields.items():
            for first in (True, False):
                with self.subTest(field=field, first=first):
                    events = self.fixture()
                    extra = {'type': 'assistant', 'session_id': events[0]['session_id'], field: conflict}
                    events.insert(0 if first else 1, extra)
                    parsed = self.parse(events)
                    self.assertFalse(parsed['valid'])

    def test_sdk_quota_attestation_and_exact_types_are_required(self):
        fields = {'api_error_status': True, 'api_error_origin': [], 'is_api_error_message': 1, 'api_error': {}, 'api_error_params': []}
        for (field, bad) in fields.items():
            with self.subTest(field=field):
                events = self.fixture()
                events[0][field] = bad
                parsed = self.parse(events)
                self.assertFalse(parsed['valid'])
        for field in ('api_error_status', 'api_error_origin', 'is_api_error_message'):
            events = self.fixture()
            for event in events:
                event.pop(field, None)

    def test_nested_alias_and_event_types_remain_distinct_after_public_capture(self):
        from cross_check_capture import public_event
        cases = (('isUsingOverage', False, 0), ('isUsingOverage', False, 0.0), ('resetsAt', 1793132400, 1793132400.0), ('nestedHistory', [False, True], [0, 1]), ('nestedHistory', [False, True], [True, False]))
        for (field, original, conflict) in cases:
            for aliases in (True, False):
                for first in (True, False):
                    with self.subTest(field=field, aliases=aliases, first=first):
                        events = self.fixture()
                        info = events[0]['api_error_params']['rate_limit_info']
                        info[field] = original
                        alternative = json.loads(json.dumps(events[0]['api_error_params']))
                        alternative['rate_limit_info'][field] = conflict
                        if aliases:
                            events[0]['apiErrorParams'] = alternative
                        else:
                            events.insert(0 if first else 1, {'type': 'assistant', 'session_id': events[0]['session_id'], 'api_error_params': alternative})
                        parsed = self.parse([public_event(e) for e in events])
                        self.assertFalse(parsed['valid'])
                        self.assertTrue(parsed['schema_errors'])

    def test_equal_nested_dicts_allow_different_key_order(self):
        events = self.fixture()
        info = events[0]['api_error_params']['rate_limit_info']
        info['nestedHistory'] = [{'enabled': False, 'value': 0}, True]
        reordered = dict(reversed(list(info.items())))
        events[0]['apiErrorParams'] = {'rate_limit_info': reordered}
        events.insert(1, {'type': 'assistant', 'session_id': events[0]['session_id'], 'api_error_params': {'rate_limit_info': reordered}})
        parsed = self.parse(events)
        self.assertTrue(parsed['valid'])
        del info['nestedHistory']
        del reordered['nestedHistory']
        parsed = self.parse(events)
        self.assertTrue(parsed['valid'])

    def parse(self, events):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'events'
            path.write_text('\n'.join((json.dumps(e) for e in events)))
            return read_claude(str(path))

    def quota(self, **info):
        return self.parse([{'type': 'assistant', 'is_api_error_message': True, 'error': 'rate_limit', 'api_error_kind': 'usage_limit_reached', 'is_api_error_message': True, 'api_error_status': 429, 'api_error_origin': 'first_party', 'api_error_params': {'rate_limit_info': {'status': 'rejected', 'isUsingOverage': False, 'rateLimitType': 'seven_day', **info}}, 'message': {'content': [{'type': 'thinking', 'thinking': 'hidden'}, {'type': 'text', 'text': 'quota failure'}]}}, {'type': 'result', 'is_error': True, 'result': 'quota failure', 'modelUsage': {}}])

    def test_structured_account_limit_keeps_diagnostics(self):
        parsed = self.quota()
        self.assertNotIn('hidden', json.dumps(parsed))
        self.assertEqual(parsed['models'], [])

    def test_malformed_external_shapes_are_unverified_and_preserve_raw(self):
        terminal = {'type': 'result', 'session_id': 's', 'result': 'answer', 'modelUsage': {'model': {}}}
        malformed = [None, 'diagnostic', [], {'type': 'assistant', 'message': 'diagnostic'}, {'type': 'assistant', 'message': {'content': {}}}, {'type': 'assistant', 'message': {'content': ['text']}}, {'type': 'assistant', 'message': {'content': [{'type': 'text', 'text': 7}]}}, dict(terminal, modelUsage=[]), dict(terminal, modelUsage={'model': 'bad'}), dict(terminal, result={}), dict(terminal, session_id={}), dict(terminal, is_error='false'), {'type': 'system', 'session_id': []}, {'type': 'assistant', 'api_error_kind': {}, 'api_error_params': []}]
        for value in malformed:
            with self.subTest(value=value), tempfile.TemporaryDirectory() as temp:
                path = Path(temp) / 'raw'
                original = json.dumps(value) + '\n' + json.dumps(terminal)
                path.write_text(original)
                parsed = read_claude(str(path))
                self.assertFalse(parsed['valid'])
                self.assertTrue(parsed['schema_errors'])
                self.assertEqual(path.read_text(), original)

    def test_auth_synthetic_message_is_not_observed_model(self):
        parsed = self.parse([{'type': 'assistant', 'error': 'authentication_failed', 'message': {'model': '<synthetic>', 'content': [{'type': 'text', 'text': 'Not logged in'}]}}, {'type': 'result', 'is_error': True, 'result': 'Not logged in', 'modelUsage': {}}])
        self.assertTrue(parsed['is_error'])
        self.assertEqual(parsed['models'], [])
        self.assertIn('authentication_failed', parsed['error_details'])
if __name__ == '__main__':
    unittest.main()
