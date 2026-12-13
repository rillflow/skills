"""旧モデル方針から独立した失敗・型・原本保持の回帰を保存する。"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/cross-check/scripts'))
import collect_meta
from claude_events import read_claude
from cross_check_capture import public_event

class ClaudeFailureEventsTest(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.fixture = ROOT / 'tests/fixtures/claude-fable-model-credits.jsonl'
        home = self.root / 'home'
        home.mkdir()
        env = patch.dict(os.environ, {'HOME': str(home)})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop('CROSS_CHECK_HOOK_REPLY', None)

    def events(self):
        return [json.loads(line) for line in self.fixture.read_text().splitlines()]

    def parse(self, events):
        raw = self.root / 'events.jsonl'
        raw.write_text('\n'.join((json.dumps(event) for event in events)))
        return read_claude(str(raw))

    def test_native_model_credits_preserves_error_fields(self):
        parsed = self.parse(self.events())
        self.assertEqual(parsed['error_kind'], 'model_requires_usage_credits')
        self.assertIsNone(parsed['rate_limit_info'])
        self.assertEqual(parsed['models'], [])

    def test_error_terminal_without_result_preserves_empty_body(self):
        for name in ('claude-session-quota.jsonl', 'claude-fable-model-credits.jsonl'):
            with self.subTest(fixture=name):
                events = [json.loads(line) for line in (ROOT / 'tests/fixtures' / name).read_text().splitlines()]
                events[-1].pop('result', None)
                parsed = self.parse(events)
                self.assertTrue(parsed['valid'])
                self.assertTrue(parsed['is_error'])
                self.assertEqual(parsed['body'], '')

    def test_alias_conflicts_and_mixed_session_diagnostics(self):
        events = self.events()
        events[0]['api_error_kind'] = 'usage_limit_reached'
        self.assertFalse(self.parse(events)['valid'])
        events = self.events()
        events[-1]['session_id'] = 'other-session'
        self.assertTrue(self.parse(events)['mixed_sessions'])
        events = self.events()
        events.insert(1, {'type': 'assistant', 'session_id': events[0]['session_id'], 'api_error_params': {'consent_required': True}})
        events[0]['api_error_params'] = {}
        self.assertFalse(self.parse(events)['valid'])

    def observed_rate_event(self, sid):
        return {'type': 'rate_limit_event', 'uuid': 'fixture-event', 'session_id': sid, 'rate_limit_info': {'status': 'rejected', 'resetsAt': 100, 'rateLimitType': 'seven_day_overage_included', 'overageStatus': 'rejected', 'overageDisabledReason': 'org_level_disabled', 'isUsingOverage': False, 'unifiedWindows': {'five_hour': {'utilization': 0.06, 'resetsAt': 100, 'status': 'allowed'}, 'seven_day': {'utilization': 0.98, 'resetsAt': 100, 'status': 'allowed_warning', 'surpassedThreshold': 0.75}, 'seven_day_overage_included': {'utilization': 1, 'resetsAt': 100, 'status': 'rejected', 'surpassedThreshold': 1}}}}

    def test_rate_event_preserved_as_distinct_diagnostic(self):
        events = self.events()
        rate = self.observed_rate_event(events[0]['session_id'])
        events.insert(1, rate)
        parsed = self.parse([public_event(e) for e in events])
        self.assertEqual(parsed['rate_limit_events'], [rate])
        self.assertIsNone(parsed['rate_limit_info'])
        self.assertTrue(parsed['rate_limit_events_safe'])
        snapshot = self.observed_rate_event(events[0]['session_id'])
        snapshot['rate_limit_info']['status'] = 'allowed_warning'
        events.insert(1, snapshot)
        parsed = self.parse(events)
        self.assertEqual(parsed['rate_limit_events'], [snapshot, rate])
        self.assertTrue(parsed['rate_limit_events_safe'])

    def test_rate_event_unknown_fields_and_shapes_remain_observable(self):
        variants = [({'overageDisabledReason': 'org_level_disabled_until'}, None), ({'spend_cap': 1}, None), ({'balance': 0}, None), ({'consent': True}, None), ({'unknown': None}, None), ({'isUsingOverage': True}, None), ({'status': []}, None), ({'rate_limit_type': 'other'}, None), ({'unifiedWindows': {'unknown': {}}}, None), ({}, 'other-session'), ({}, ''), ({}, 3)]
        for (changes, sid) in variants:
            with self.subTest(changes=changes, sid=sid):
                events = self.events()
                rate = self.observed_rate_event(events[0]['session_id'])
                rate['rate_limit_info'].update(changes)
                if sid is not None:
                    rate['session_id'] = sid
                events.insert(1, rate)
                parsed = self.parse(events)
                self.assertEqual(parsed['rate_limit_events'], [rate])
                self.assertFalse(parsed['rate_limit_events_safe'])
        for info in (None, [], 'invalid'):
            events = self.events()
            rate = self.observed_rate_event(events[0]['session_id'])
            rate['rate_limit_info'] = info
            events.insert(1, rate)
            self.assertFalse(self.parse(events)['rate_limit_events_safe'])
        events = [{'type': 'result', 'session_id': 'ok', 'result': 'answer', 'is_error': False, 'modelUsage': {'claude-opus-5-5': {}}}, {'type': 'rate_limit_event', 'session_id': 'other', 'rate_limit_info': {'unknown': 1}}]
        parsed = self.parse(events)
        self.assertTrue(parsed['valid'])
        self.assertEqual(parsed['body'], 'answer')
        self.assertFalse(parsed['rate_limit_events_safe'])

    def test_timestamped_capture_preserves_unknown_rate_fields(self):
        events = self.events()
        rate = self.observed_rate_event(events[0]['session_id'])
        for (changes, expected) in (({}, True), ({'billing_consent_required': True}, False)):
            with self.subTest(changes=changes):
                event = {**rate, **changes}
                captured = public_event(event)
                captured['captured_at'] = 123.5
                parsed = self.parse([events[0], captured, events[-1]])
                self.assertEqual(parsed['rate_limit_events'], [event])
                self.assertEqual(parsed['rate_limit_events_safe'], expected)
        for timestamp in ('invalid', None, 10 ** 400):
            captured = public_event(rate)
            captured['captured_at'] = timestamp
            self.assertFalse(self.parse([events[0], captured, events[-1]])['rate_limit_events_safe'])
        for target in ('resetsAt', 'window'):
            event = self.observed_rate_event(events[0]['session_id'])
            if target == 'window':
                event['rate_limit_info']['unifiedWindows']['five_hour']['utilization'] = 10 ** 400
            else:
                event['rate_limit_info'][target] = 10 ** 400
            parsed = self.parse([events[0], public_event(event), events[-1]])
            self.assertTrue(parsed['valid'])
            self.assertFalse(parsed['rate_limit_events_safe'])

    def test_public_capture_and_meta_preserve_original_model_error(self):
        events = [public_event(event) for event in self.events()]
        parsed = self.parse(events)
        raw = self.root / 'events.jsonl'
        original = raw.read_bytes()
        args = collect_meta.parse(['--side', 'claude', '--model', 'claude-fable-5-1', '--effort', 'high', '--exit-code', '1', '--timeout', '300', '--started-at', 's', '--ended-at', 'e', '--elapsed', '1', '--prompt-file', str(self.root / 'prompt'), '--cwd', str(self.root), '--out', str(self.root / 'out'), '--err', str(self.root / 'err'), '--raw', str(raw), '--meta', str(self.root / 'meta')])
        (meta, code) = collect_meta.collect(args)
        self.assertEqual((code, meta['status']), (1, 'error'))
        self.assertEqual(meta['claude_error']['error_kind'], 'model_requires_usage_credits')
        self.assertIsNone(meta['model_observed'])
        self.assertEqual(raw.read_bytes(), original)
if __name__ == '__main__':
    unittest.main()
