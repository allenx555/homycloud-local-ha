"""Exercise the published read-only check without sockets or real home data."""
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
from unittest.mock import patch
import unittest

from custom_components.homycloud_local import check_home
from custom_components.homycloud_local.profiles import generate_inventory
from custom_components.homycloud_local.protocol.probe import ProbeError, probe_inventory
from custom_components.homycloud_local.protocol.state import StateStore
from tests.test_setup import household


class ObservationTests(unittest.TestCase):
    def setUp(self):
        self.now = 0.
        self.store = StateStore()
        self.matched = {}
        self.requested = []
        self.closed = False
        self.change = None
        self.read_only = True
        self.report_keys = {'switch_1'}

    def start(self):
        pass

    def request(self, did):
        self.requested.append(did)
        if self.report_keys:
            self.matched[did] = self.report_keys

    def poll(self):
        value = 'true' if 2 < self.now < 3 else 'false'
        for key in ('switch_1', 'switch_2'):
            self.store.update('fixture-0', key, value)

    def close(self):
        self.closed = True

    def watch(self, timeout=4):
        config = generate_inventory(household('panel_2'))
        def factory(**kwargs):
            self.assertIs(kwargs['read_only'], True)
            return self
        def advance(seconds):
            self.now += seconds
        result = probe_inventory(config, watch=True, timeout=timeout, factory=factory,
                                 clock=lambda: self.now, sleep=advance)
        self.assertTrue(self.closed)
        return check_home.summary(result)

    def test_only_matched_channels_count_and_summary_is_anonymous(self):
        data = self.watch()
        self.assertEqual(data['status'], 'partial')
        self.assertEqual(data['queried_devices'], 1)
        self.assertEqual(data['responding_devices'], 1)
        self.assertEqual(data['attribute_count'], 1)
        self.assertEqual(data['expected_attributes'], 2)
        self.assertEqual(data['changed_switches'], 1)
        self.assertEqual(data['returned_switches'], 1)
        self.assertFalse(data['control_writer_created'])
        self.assertTrue(data['read_only'])
        for secret in ('fixture', '192.168.', 'Device 0', 'switch_1', 'switch_2', 'partition', 'dds_xml'):
            self.assertNotIn(secret, json.dumps(data))

    def test_no_query_response_despite_unsolicited_reports(self):
        self.report_keys.clear()
        data = self.watch()
        self.assertEqual(data['status'], 'no_reply')
        self.assertIsNone(data['first_reply_ms'])
        self.assertEqual(data['changed_switches'], 0)

    def test_samples_after_first_reply_are_observed_without_command_retries(self):
        self.report_keys.add('switch_2')
        data = self.watch(45)
        self.assertEqual(data['status'], 'matched')
        self.assertEqual(data['returned_switches'], 2)
        self.assertEqual(len(self.requested), 2)

    def test_unexpected_writer_aborts_before_query_and_closes(self):
        self.change = object()
        with self.assertRaisesRegex(ProbeError, 'runtime_conflict'):
            self.watch()
        self.assertTrue(self.closed)
        self.assertFalse(self.requested)

    def test_cli_only_reports_safe_codes_without_private_paths(self):
        stdout = io.StringIO()
        with redirect_stdout(stdout):
            self.assertEqual(check_home.main(['--inventory', 'missing-private-path-fixture']), 2)
        self.assertEqual(json.loads(stdout.getvalue()), {'status': 'invalid_inventory'})
        stdout = io.StringIO()
        with redirect_stdout(stdout), patch.object(
                check_home, 'probe_inventory', side_effect=ProbeError('sensitive text')):
            path = Path(__file__).parent / 'fixtures/panel.json'
            self.assertEqual(check_home.main(['--inventory', str(path)]), 2)
        self.assertEqual(json.loads(stdout.getvalue()), {'status': 'dds_error'})
