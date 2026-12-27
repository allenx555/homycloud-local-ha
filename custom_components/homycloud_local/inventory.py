"""Validate household data before any device indexing or native DDS imports."""
import json
import math
from xml.etree import ElementTree as ET

from .const import PLATFORMS
from .schedule_links import collect_schedule_links

SCHEMA_VERSION = 1
MAX_INVENTORY_BYTES = 4 * 1024 * 1024
HVAC_MODES = {'off', 'auto', 'heat', 'cool', 'heat_cool', 'dry', 'fan_only'}


class InventoryError(ValueError):
    """Report a structural location, never a private ID, partition or field value."""


def require(condition, location):
    if not condition:
        raise InventoryError(location)


def text(value):
    return isinstance(value, str) and bool(value.strip()) and '\x00' not in value


def unique_strings(items):
    return (isinstance(items, list) and bool(items)
            and all(text(item) for item in items) and len(set(items)) == len(items))


def _object(pairs):
    result = {}
    for key, val in pairs:
        require(key not in result, 'JSON (duplicate key)')
        result[key] = val
    return result


def parse_json(raw):
    require(isinstance(raw, str) and len(raw.encode('utf-8')) <= MAX_INVENTORY_BYTES, 'JSON size')
    try:
        return json.loads(raw, object_pairs_hook=_object)
    except (json.JSONDecodeError, RecursionError):
        raise InventoryError('JSON') from None


def _finite(value):
    return type(value) in (int, float) and -1e12 <= value <= 1e12 and math.isfinite(value)


def _validate_entity(spec, path):
    require(isinstance(spec, dict), path)
    component = spec.get('component')
    require(component in PLATFORMS, path + '.component')
    require(text(spec.get('name')), path + '.name')
    extra = spec.get('extra', {})
    require(isinstance(extra, dict), path + '.extra')
    for field in ('display_values', 'command_values'):
        mapping = spec.get(field, {})
        require(isinstance(mapping, dict) and all(
            text(val) or type(val) is bool or _finite(val) for val in mapping.values()
        ), path + '.' + field)
    if component == 'number':
        step = extra.get('step', 1)
        require(_finite(extra.get('min')) and _finite(extra.get('max'))
                and extra['min'] < extra['max'], path + '.extra.min/max')
        require(_finite(step) and step >= 1e-9 and step <= extra['max'] - extra['min'],
                path + '.extra.step')
    if component == 'select':
        options = extra.get('options')
        require(unique_strings(options), path + '.extra.options')
        require(set(spec.get('command_values', {})).issubset(options), path + '.command_values')
    return component


def _validate_device(device, index, seen):
    path = f'devices[{index}]'
    require(isinstance(device, dict), path)
    did = device.get('id')
    require(text(did) and did == did.strip() and did not in seen and
            not did.startswith('REPLACE_WITH_') and did != '0' * 31 + '1', path + '.id')
    seen.add(did)
    require(text(device.get('name')), path + '.name')
    if 'model' in device:
        require(text(device['model']), path + '.model')
    if 'query_keys' in device:
        require(unique_strings(device['query_keys']), path + '.query_keys')
    if 'invert_position' in device:
        require(type(device['invert_position']) is bool, path + '.invert_position')
    entities = device.get('entities')
    require(isinstance(entities, dict) and entities, path + '.entities')
    types = set()
    for j, (key, spec) in enumerate(entities.items()):
        field = path + f'.entities[{j}]'
        require(text(key) and key == key.strip(), field + '.key')
        types.add(_validate_entity(spec, field))
    if 'cover' in types:
        require(device.get('kind') == 'cover', path + '.kind')
    if 'climate' in types or 'hvac' in device:
        caps = device.get('hvac')
        require(isinstance(caps, dict), path + '.hvac')
        if 'climate' in types:
            require(entities.get('switch', {}).get('component') == 'switch', path + '.entities.switch')
        for flag in ('mode', 'fan', 'temperature'):
            require(type(caps.get(flag, False)) is bool, path + '.hvac.' + flag)
        modes = caps.get('modes')
        require(isinstance(modes, dict) and 'off' in modes and modes['off'] is None
                and len(modes) > 1 and set(modes) <= HVAC_MODES
                and all(raw is None or text(raw) for raw in modes.values()), path + '.hvac.modes')


def validate_partition(partition):
    require(text(partition) and partition == partition.strip()
            and not partition.startswith('REPLACE_WITH_')
            and not any(c in partition for c in '*?[]'), 'partition')


def validate_inventory(config):
    """Accept legacy inventories, retaining only explicitly used top-level fields."""
    require(isinstance(config, dict), 'root')
    version = config.get('schema_version', SCHEMA_VERSION)
    require(type(version) is int and version == SCHEMA_VERSION, 'schema_version')
    validate_partition(config.get('partition'))
    xml = config.get('dds_xml')
    require(text(xml) and '<!DOCTYPE' not in xml.upper() and '<!ENTITY' not in xml.upper(), 'dds_xml')
    try:
        root = ET.fromstring(xml)
    except (ET.ParseError, ValueError):
        raise InventoryError('dds_xml') from None
    require(root.tag.rsplit('}', 1)[-1] == 'CycloneDDS', 'dds_xml')
    devices = config.get('devices')
    require(isinstance(devices, list) and devices, 'devices')
    seen = set()
    for index, device in enumerate(devices):
        _validate_device(device, index, seen)
    try:
        collect_schedule_links(devices)
    except ValueError:
        raise InventoryError('schedule_entities') from None
    result = {key: config[key] for key in ('devices', 'partition', 'dds_xml')}
    # Leave legacy files untouched, including their permission fingerprints.
    if 'schema_version' in config:
        result['schema_version'] = version
    if 'zigbee_readback' in config:
        from .protocol.zigbee import validate_readback
        try:
            result['zigbee_readback'] = validate_readback(config['zigbee_readback'], devices)
        except (ValueError, TypeError):
            raise InventoryError('zigbee_readback') from None
    return result
