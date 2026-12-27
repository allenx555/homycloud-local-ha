import copy
import json
from types import SimpleNamespace as S
import unittest

from custom_components.homycloud_local.protocol.feedback import confirmed
from custom_components.homycloud_local.protocol.state import StateStore
from custom_components.homycloud_local.protocol.zigbee import (
    ZigbeeReadback, merged_snapshot, property_available, validate_readback,
)


def fixture():
    devices = [{'id': 'fixture', 'entities': {
        'switch_1': {'component': 'switch'}, 'switch_2': {'component': 'switch'},
        'temperature': {'component': 'sensor'}}}]
    config = {'host': '192.0.2.1', 'gateway_eui': '0000000000000001', 'devices': {
        'fixture': {'eui64': '0000000000000002',
                    'endpoints': {'1': 'switch_1', '2': 'switch_2'}}}}
    return devices, config


def report(endpoint=1, raw='0x01', **extra):
    return dict({'clusterId': '0x0006', 'attributeId': '0x0000',
                 'attributeDataType': '0x10', 'attributeBuffer': raw, 'srcCmdId': '0x0A',
                 'deviceEndpoint': {'eui64': '0x0000000000000002', 'endpoint': endpoint}}, **extra)


class RadioTests(unittest.TestCase):
    def setUp(self):
        self.now = 100
        devices, config = fixture()
        self.radio = ZigbeeReadback(validate_readback(config, devices), clock=lambda: self.now)
        self.radio.subscribed = True

    def receive(self, data, **kwargs):
        return self.radio.receive(self.radio.topic, json.dumps(data).encode(), **kwargs)

    def test_real_report_fills_empty_dds_without_changing_identity(self):
        self.assertTrue(self.receive(report()))
        snapshot = merged_snapshot(StateStore(), self.radio, self.now)
        self.assertEqual(snapshot['values']['fixture'], {'switch_1': 'true'})
        self.assertTrue(property_available(snapshot, 'fixture', 'switch_1'))
        self.assertFalse(property_available(snapshot, 'fixture', 'switch_2'))

    def test_dds_query_cannot_overwrite_fresh_radio_or_keep_expired_property_online(self):
        store = StateStore()
        store.update('fixture', 'switch_1', 'false', 99999999999999)
        store.last_seen['fixture'] = self.now
        self.receive(report())
        self.assertEqual(merged_snapshot(store, self.radio, self.now)['values']['fixture']['switch_1'], 'true')
        self.now += 181
        store.last_seen['fixture'] = self.now
        snapshot = merged_snapshot(store, self.radio, self.now)
        self.assertNotIn('switch_1', snapshot['values']['fixture'])
        self.assertFalse(property_available(snapshot, 'fixture', 'switch_1'))
        self.assertEqual(store.snapshot()['fixture']['switch_1'], 'false')

    def test_retained_malformed_wrong_source_failed_and_unmapped_frames_are_ignored(self):
        self.assertFalse(self.receive(report(), retained=True))
        self.assertFalse(self.radio.receive('wrong/topic', json.dumps(report()).encode()))
        for bad in [b'not-json', b'[]', b'null', b'\xff', b'x' * 4097]:
            self.assertFalse(self.radio.receive(self.radio.topic, bad))
        for value in [report(3), report(status='0x01'), report(raw='0xFF'),
                      report(clusterId='0x0102'), report(attributeId='0x0001'),
                      report(attributeDataType='0x20'), report(srcCmdId='0x0B'),
                      report(deviceEndpoint={'eui64': '0000000000000003', 'endpoint': 1}),
                      report(deviceEndpoint={'eui64': '0000000000000002', 'endpoint': True})]:
            self.assertFalse(self.receive(value))
        self.assertEqual(self.radio.values, {})

    def test_only_matched_timely_successful_reads_can_supply_state(self):
        reply = report(srcCmdId='0x01', status='0x00')
        self.assertFalse(self.receive(reply))
        self.radio.active = (('fixture', 'switch_2'), 99)
        self.assertFalse(self.receive(reply))
        self.radio.active = (('fixture', 'switch_1'), 94)
        self.assertFalse(self.receive(reply))
        self.radio.active = (('fixture', 'switch_1'), 99)
        self.assertTrue(self.receive(reply))
        self.assertIsNone(self.radio.active)
        self.assertEqual(self.radio.samples('fixture')['switch_1'].received_monotonic, 99)

    def test_solicited_reads_supply_values_but_never_confirm_commands(self):
        self.radio.active = (('fixture', 'switch_1'), 99)
        self.receive(report(srcCmdId='0x01', status='0x00'))
        self.assertFalse(confirmed(self.radio.feedback('fixture'), 'switch_1', True, 99.5, {}))
        self.radio.active = (('fixture', 'switch_1'), 100)
        self.now = 101
        self.receive(report(srcCmdId='0x01', status='0x00'))
        self.assertEqual(self.radio.samples('fixture')['switch_1'].value,'true')
        self.assertFalse(confirmed(self.radio.feedback('fixture'), 'switch_1', True, 99.5, {}))
        self.receive(report())
        self.assertTrue(confirmed(self.radio.feedback('fixture'), 'switch_1', True, 99.5, {}))

    def test_late_reply_in_a_new_window_does_not_acknowledge_control(self):
        pair=('fixture','switch_1')
        self.radio.active=(pair,99)
        self.receive(report(raw='0x00'))
        self.assertGreater(self.radio.blocked_until[pair],self.now)
        self.now=106
        self.radio.active=(pair,105)
        self.receive(report(srcCmdId='0x01', status='0x00'))
        self.assertFalse(confirmed(self.radio.feedback('fixture'),'switch_1',True,100.5,{}))

    def test_radio_does_not_revive_expired_unmapped_dds_values(self):
        store=StateStore()
        store.update('fixture','temperature','23',99)
        store.last_seen['fixture']=1
        self.receive(report())
        snap=merged_snapshot(store,self.radio,self.now)
        self.assertTrue(property_available(snap,'fixture','switch_1'))
        self.assertFalse(property_available(snap,'fixture','temperature'))

    def test_old_read_cannot_replace_later_spontaneous_report(self):
        self.receive(report())
        self.radio.active = (('fixture', 'switch_1'), 99)
        self.now = 101
        self.assertFalse(self.receive(report(raw='0x00', srcCmdId='0x01', status='0x00')))
        self.assertEqual(self.radio.samples('fixture')['switch_1'].value, 'true')

    def test_transport_loss_invalidates_physical_state_without_touching_dds(self):
        self.receive(report())
        self.radio._disconnected(None, None, None, None, None)
        self.assertEqual(self.radio.samples('fixture'), {})
        self.assertFalse(self.receive(report()))
        store = StateStore(); store.update('other', 'switch_1', 'true')
        snapshot = merged_snapshot(store, self.radio, __import__('time').monotonic())
        self.assertTrue(property_available(snapshot, 'other', 'switch_1'))

    def test_validation_rejects_ambiguous_or_non_switch_mapping(self):
        devices, config = fixture()
        cases = []
        for key, value in [('host', 'host;command'), ('gateway_eui', 'x'), ('port', True),
                           ('interval', 1), ('freshness', 120)]:
            bad = copy.deepcopy(config); bad[key] = value; cases.append(bad)
        for endpoint, key in [('0', 'switch_1'), ('241', 'switch_1'),
                              ('01', 'switch_1'), ('1', 'temperature'), ('2', 'switch_1')]:
            bad = copy.deepcopy(config)
            bad['devices']['fixture']['endpoints'][endpoint] = key
            cases.append(bad)
        for bad in cases:
            with self.subTest(config=bad), self.assertRaises(ValueError):
                validate_readback(bad, devices)


class FakeTransport:
    def __init__(self):
        self.stage = 0
        self.published = []
        self.connected = False
    def connect(self, host, port, keepalive):
        self.connected = True
        return 0
    def subscribe(self, topic, qos):
        return (0, 1)
    def loop(self, timeout):
        if not self.connected: return 4
        if self.stage == 0:
            self.on_connect(self, None, {}, 0, None)
        elif self.stage == 1:
            self.on_subscribe(self, None, 1, [S(is_failure=False)], None)
        self.stage += 1
        return 0
    def publish(self, topic, payload, qos, retain):
        self.published.append((topic, json.loads(payload), qos, retain))
        return S(rc=0)
    def disconnect(self):
        self.connected = False


class SchedulingTests(unittest.TestCase):
    def test_lost_read_is_retried_without_fabricating_or_refreshing_state(self):
        devices, raw = fixture(); now = [100]; client = FakeTransport()
        radio = ZigbeeReadback(validate_readback(raw, devices), clock=lambda: now[0],
                               client_factory=lambda:client)
        radio.poll();radio.poll()
        self.assertEqual(radio.active[0], ('fixture','switch_1'))
        now[0] = 106;radio.poll()
        self.assertEqual(radio.read_failures[('fixture','switch_1')],1)
        self.assertEqual(radio.due[('fixture','switch_1')],111)
        self.assertEqual(radio.samples('fixture'),{})
        self.assertEqual(radio.active[0], ('fixture','switch_2'))
        radio.receive(radio.topic,json.dumps(report(endpoint=2,srcCmdId='0x01',status='0x00')).encode())
        now[0]=111.1;radio.poll()
        self.assertEqual(radio.active[0],('fixture','switch_1'))
        radio.receive(radio.topic,json.dumps(report(srcCmdId='0x01',status='0x00')).encode())
        self.assertEqual(radio.read_failures[('fixture','switch_1')],0)
        self.assertEqual(radio.samples('fixture')['switch_1'].value,'true')

    def test_subscription_single_flight_priority_and_reconnect_emit_only_reads(self):
        devices, raw = fixture(); now = [100]; clients = []
        def factory():
            client = FakeTransport(); clients.append(client); return client
        radio = ZigbeeReadback(validate_readback(raw, devices), clock=lambda: now[0], client_factory=factory)
        radio.poll()
        self.assertEqual(clients[0].published, [])  # wait for SUBACK
        radio.poll()
        self.assertEqual(len(clients[0].published), 1)
        for _ in range(5): radio.poll()
        self.assertEqual(len(clients[0].published), 1)  # one CLI frame in flight
        radio.request_now('fixture', 'switch_1')
        radio.receive(radio.topic, json.dumps(report(srcCmdId='0x01', status='0x00')).encode())
        now[0] += 1
        radio.poll()
        self.assertEqual(radio.active[0], ('fixture', 'switch_1'))  # command read has priority
        clients[0].connected = False
        radio.poll()
        self.assertEqual(radio.values, {})
        now[0] += 31
        radio.poll(); radio.poll()
        self.assertEqual(len(clients), 2)
        for client in clients:
            for topic, payload, qos, retain in client.published:
                self.assertEqual(qos, 0); self.assertFalse(retain)
                commands = [c['commandcli'] for c in payload['commands']]
                self.assertEqual(commands[:2], ['zcl global direction 0', 'zcl global read 0x0006 0x0000'])
                self.assertTrue(commands[2].startswith('plugin device-table send {'))
        radio.close()
        self.assertFalse(clients[-1].connected)
