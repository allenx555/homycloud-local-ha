"""Optional local OnOff reads, independent of the gateway's DDS attribute cache.

Only documented attribute READ commands are emitted. All MQTT work, callbacks,
state and CLI frame construction belong to the existing DDS worker thread.
"""
import ipaddress
import json
import logging
import re
import time
from uuid import uuid4

from .state import Sample

_LOGGER = logging.getLogger(__name__)


def _eui(value):
    if not isinstance(value, str):
        raise ValueError('Zigbee EUI must be a hexadecimal string')
    value = value.removeprefix('0x').upper()
    if not re.fullmatch(r'[0-9A-F]{16}', value):
        raise ValueError('Zigbee EUI must contain 16 hexadecimal digits')
    return value


def validate_readback(raw, devices):
    """Allow only explicitly mapped OnOff entities; never infer UUID/EUI links."""
    if not isinstance(raw, dict):
        raise ValueError('zigbee_readback must be an object')
    address = ipaddress.ip_address(raw.get('host', ''))
    if (not isinstance(raw.get('host'), str) or address.version != 4 or not address.is_private
            or address.is_multicast or address.is_loopback or address.is_link_local
            or address.is_unspecified or address.is_reserved):
        raise ValueError('A local gateway IPv4 address is required')
    host = str(address)
    port = raw.get('port', 1883)
    interval = raw.get('interval', 120)
    freshness = raw.get('freshness', 180)
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError('Invalid Zigbee MQTT port')
    if type(interval) is not int or not 60 <= interval <= 600:
        raise ValueError('Zigbee read interval must be 60..600 seconds')
    if type(freshness) is not int or not interval + 10 <= freshness <= 900:
        raise ValueError('Zigbee freshness must exceed the read interval by at least 10 seconds')
    inventory = {d['id']: d for d in devices}
    mappings = raw.get('devices')
    if not isinstance(mappings, dict) or not mappings:
        raise ValueError('Zigbee device mappings are required')
    result, used = {}, set()
    for did, mapping in mappings.items():
        if did not in inventory or not isinstance(mapping, dict):
            raise ValueError('Unknown Zigbee inventory device')
        eui = _eui(mapping.get('eui64'))
        endpoints = mapping.get('endpoints')
        if not isinstance(endpoints, dict) or not endpoints:
            raise ValueError('Zigbee endpoint mappings are required')
        normalized = {}
        for endpoint, key in endpoints.items():
            if not isinstance(endpoint, str) or not re.fullmatch(r'[1-9][0-9]{0,2}', endpoint):
                raise ValueError('Invalid Zigbee endpoint')
            number = int(endpoint)
            if not 1 <= number <= 240 or not isinstance(key, str):
                raise ValueError('Invalid Zigbee endpoint or property')
            if not re.fullmatch(r'switch_[1-9][0-9]*', key):
                raise ValueError('Only numbered OnOff switch properties support Zigbee reads')
            if inventory[did].get('entities', {}).get(key, {}).get('component') != 'switch':
                raise ValueError('Zigbee property is not an inventory switch')
            if (eui, number) in used or key in normalized.values():
                raise ValueError('Duplicate Zigbee endpoint or property mapping')
            used.add((eui, number))
            normalized[endpoint] = key
        result[did] = {'eui64': eui, 'endpoints': normalized}
    return {'host': host, 'port': port, 'gateway_eui': _eui(raw.get('gateway_eui')),
            'interval': interval, 'freshness': freshness, 'devices': result}


def _hex(value):
    if type(value) is int:
        return value
    if isinstance(value, str) and re.fullmatch(r'0x[0-9a-fA-F]{1,4}', value):
        return int(value, 16)
    return None


class ZigbeeReadback:
    def __init__(self, config, *, clock=time.monotonic, client_factory=None):
        self.config, self.clock = config, clock
        self.client_factory = client_factory
        self.values = {}
        self.targets, self.reverse = {}, {}
        for did, mapping in config['devices'].items():
            for endpoint, key in mapping['endpoints'].items():
                target = (mapping['eui64'], int(endpoint))
                self.targets[(did, key)] = target
                self.reverse[target] = (did, key)
        self.due = dict.fromkeys(self.targets, 0)
        self.read_failures = dict.fromkeys(self.targets, 0)
        self.priority = []
        self.active = None
        self.blocked_until = {}
        self.client = None
        self.subscribed = False
        self.next_connect = self.next_send = 0
        self.connect_started = 0
        self.topic = f"gw/{config['gateway_eui']}/zclresponse"

    def manages(self, did, key):
        return (did, key) in self.targets

    def samples(self, did, now=None):
        now = self.clock() if now is None else now
        return {key: sample for key, sample in self.values.get(did, {}).items()
                if 0 <= now - sample.received_monotonic < self.config['freshness']}

    def feedback(self, did, now=None):
        # This gateway's CLI frames do not carry a reliable transaction ID. A
        # solicited reply can update display data but never prove a later command.
        return {key:sample for key,sample in self.samples(did,now).items()
                if sample.queried_at is None}

    def request_now(self, did, key):
        pair = (did, key)
        if pair in self.targets:
            self.due[pair] = self.clock() + .3
            if pair not in self.priority:
                self.priority.append(pair)

    def _connected(self, client, userdata, flags, reason, properties):
        if reason != 0:
            raise OSError('Zigbee MQTT connection refused')
        rc, _ = client.subscribe(self.topic, qos=0)
        if rc:
            raise OSError('Zigbee subscription failed')

    def _subscribed(self, client, userdata, mid, reasons, properties):
        if not reasons or any(getattr(reason, 'is_failure', False) for reason in reasons):
            raise OSError('Zigbee subscription refused')
        self.subscribed = True

    def _disconnected(self, client, userdata, flags, reason, properties):
        self.subscribed = False
        self.values.clear()
        self.active = None

    def _message(self, client, userdata, message):
        self.receive(message.topic, message.payload, retained=message.retain)

    def receive(self, topic, payload, *, retained=False):
        if not self.subscribed or retained or topic != self.topic or len(payload) > 4096:
            return False
        try:
            value = json.loads(payload)
            if not isinstance(value, dict):
                return False
            address = value.get('deviceEndpoint', {})
            if not isinstance(address, dict) or type(address.get('endpoint')) is not int:
                return False
            target = (_eui(address.get('eui64')), address['endpoint'])
            pair = self.reverse.get(target)
            if (pair is None or _hex(value.get('clusterId')) != 6
                    or _hex(value.get('attributeId')) != 0
                    or _hex(value.get('attributeDataType')) != 0x10
                    or ('status' in value and _hex(value['status']) != 0)):
                return False
            raw = value.get('attributeBuffer')
            if raw not in ('0x00', '0x01'):
                return False
            now = self.clock()
            command = _hex(value.get('srcCmdId'))
            if command == 1:
                if (not self.active or self.active[0] != pair
                        or not 0 <= now - self.active[1] < 5
                        or _hex(value.get('status')) != 0):
                    return False
                # A response to a pre-command read cannot acknowledge a later command.
                observed = self.active[1]
                self.active = None
            elif command == 0x0A:
                observed = now
                if self.active and self.active[0] == pair:
                    self.blocked_until[pair] = self.active[1] + 5
                    self.active = None
            else:
                return False
            did, key = pair
            previous = self.values.get(did, {}).get(key)
            if previous and observed < previous.received_monotonic:
                return False
            self.values.setdefault(did, {})[key] = Sample(
                'true' if raw == '0x01' else 'false', None, time.time(), observed,
                queried_at=observed if command == 1 else None)
            self.read_failures[pair] = 0
            if pair not in self.priority:
                self.due[pair] = now + self.config['interval']
            return True
        except (ValueError, TypeError, UnicodeDecodeError):
            return False

    def _drop(self):
        client, self.client = self.client, None
        self.subscribed = False
        self.values.clear()
        self.active = None
        self.due = dict.fromkeys(self.targets, 0)
        self.read_failures = dict.fromkeys(self.targets, 0)
        self.next_connect = self.clock() + 30
        if client is not None:
            try:
                client.disconnect()
            except OSError:
                pass

    def poll(self):
        now = self.clock()
        try:
            if self.client is None:
                if now < self.next_connect:
                    return
                if self.client_factory is None:
                    import paho.mqtt.client as mqtt
                    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                                         client_id='homy-read-' + uuid4().hex[:12],
                                         clean_session=True, reconnect_on_failure=False)
                else:
                    client = self.client_factory()
                self.client = client
                client.connect_timeout = 2
                client.on_connect = self._connected
                client.on_subscribe = self._subscribed
                client.on_disconnect = self._disconnected
                client.on_message = self._message
                self.connect_started = now
                if client.connect(self.config['host'], self.config['port'], keepalive=30):
                    raise OSError('Zigbee MQTT connection failed')
            if self.client.loop(timeout=0):
                raise OSError('Zigbee MQTT disconnected')
            if not self.subscribed:
                if now - self.connect_started > 5:
                    raise OSError('Zigbee MQTT subscription timed out')
                return
            if self.active and now - self.active[1] >= 5:
                pair = self.active[0]
                self.active = None
                self.read_failures[pair] += 1
                # Retry reads (never controls) before one lost response exhausts
                # the freshness window. Persistent failures retain the slow cadence.
                if pair not in self.priority:
                    self.due[pair] = now + (5 if self.read_failures[pair] <= 2
                                           else self.config['interval'])
            if self.active or now < self.next_send:
                return
            pairs = [pair for pair in self.priority
                     if self.due[pair] <= now and self.blocked_until.get(pair,0) <= now]
            if not pairs:
                pairs = [pair for pair, due in self.due.items()
                         if due <= now and self.blocked_until.get(pair,0) <= now]
            if not pairs:
                return
            pair = pairs[0]
            eui, endpoint = self.targets[pair]
            commands = ['zcl global direction 0', 'zcl global read 0x0006 0x0000',
                        f'plugin device-table send {{{eui}}} {endpoint}']
            payload = {'commands': [{'commandcli': cmd, 'postDelayMs': 100} for cmd in commands]}
            result = self.client.publish(f"gw/{self.config['gateway_eui']}/commands",
                                         json.dumps(payload), qos=0, retain=False)
            if result.rc:
                raise OSError('Zigbee read could not be sent')
            self.active = (pair, now)
            self.due[pair] = now + self.config['interval']
            if pair in self.priority:
                self.priority.remove(pair)
            self.next_send = now + 1
        except (OSError, ValueError, ImportError) as error:
            _LOGGER.warning('Local Zigbee reads unavailable (%s), retrying in 30s', type(error).__name__)
            self._drop()

    def close(self):
        self._drop()


def merged_snapshot(store, readback, now):
    values = store.snapshot()
    online = {did for did, seen in store.last_seen.items() if now - seen < 95}
    snapshot = {'values': values, 'online': sorted(online)}
    if readback is None:
        return snapshot
    snapshot['dds_online'] = sorted(online)
    managed, fresh = {}, {}
    for did, key in readback.targets:
        managed.setdefault(did, []).append(key)
        values.setdefault(did, {}).pop(key, None)
    for did in managed:
        samples = readback.samples(did, now)
        fresh[did] = list(samples)
        values[did].update({key: sample.value for key, sample in samples.items()})
        if samples:
            online.add(did)
    snapshot.update(online=sorted(online), radio_managed=managed, radio_online=fresh)
    return snapshot


def property_available(snapshot, did, key):
    if key in snapshot.get('radio_managed', {}).get(did, ()):
        return key in snapshot.get('radio_online', {}).get(did, ())
    return did in snapshot.get('dds_online', snapshot.get('online', ()))
