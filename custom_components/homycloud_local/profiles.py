"""Explicit CT gateway and panel templates shared by the HA wizard and offline CLI."""
from ipaddress import IPv4Address, IPv4Network
from xml.etree import ElementTree as ET

from .inventory import SCHEMA_VERSION, InventoryError, require, text, validate_inventory

PROFILES = ('switch', 'panel_1', 'panel_2', 'panel_3', 'panel_4',
            'cover', 'temperature', 'thermostat', 'ac', 'ac_full',
            'thermostat_aux', 'thermostat_full', 'combo', 'combo_no_target')
# These are product labels, not a mapping of physical devices or rooms. A single
# thermostat label covers incompatible sets of attributes, so it has no default.
MODEL_PROFILES = {
    '1键开关': ('panel_1',),
    '2键开关': ('panel_2',),
    '3键开关': ('panel_3',),
    '窗帘电机': ('cover',),
    '温控面板': ('thermostat', 'ac', 'ac_full', 'thermostat_aux', 'thermostat_full',
                 'combo', 'combo_no_target', 'temperature'),
}
LAN = tuple(IPv4Network(net) for net in ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16'))


def lan_address(value, field):
    try:
        address = IPv4Address(value) if isinstance(value, str) else None
    except ValueError:
        address = None
    require(address and any(address in net for net in LAN), field)
    return str(address)


def network_xml(gateway, interface=None):
    """Produce the CT-105H/WH-PL network profile. No external XML or URI inputs."""
    gateway = lan_address(gateway, 'gateway')
    args = {'autodetermine': 'true'}
    if interface:
        address = lan_address(interface, 'interface')
        require(address != gateway, 'interface')
        args = {'address':address}
    root = ET.Element('CycloneDDS')
    domain = ET.SubElement(root, 'Domain', Id='2031')
    general = ET.SubElement(domain, 'General')
    interfaces = ET.SubElement(general, 'Interfaces')
    ET.SubElement(interfaces, 'NetworkInterface', **args)
    ET.SubElement(general, 'AllowMulticast').text = 'spdp'
    discovery = ET.SubElement(domain, 'Discovery')
    ET.SubElement(discovery, 'ParticipantIndex').text = 'none'
    peers = ET.SubElement(discovery, 'Peers')
    ET.SubElement(peers, 'Peer', Address=gateway)
    ports = ET.SubElement(discovery, 'Ports')
    ET.SubElement(ports, 'Base').text = '27710'
    ET.SubElement(ports, 'DomainGain').text = '0'
    ET.SubElement(discovery, 'LeaseDuration').text = '10s'
    return ET.tostring(root, encoding='unicode')


def _entity(component, name, **extra):
    result = {'component':component, 'name':name}
    if extra:
        result['extra'] = extra
    return result


def expand_device(row):
    """Map an explicitly selected profile. Never guess a household ID or capability."""
    require(isinstance(row, dict), 'device')
    require(set(row) <= {'id', 'name', 'model', 'profile', 'invert_position'}, 'device fields')
    profile = row.get('profile')
    model = row.get('model') or ''
    require(isinstance(model, str), 'model')
    if not profile or profile == 'by_model':
        candidates = MODEL_PROFILES.get(model.strip(), ())
        require(len(candidates) == 1, 'profile')
        profile = candidates[0]
    require(profile in PROFILES, 'profile')
    did, name = row.get('id'), row.get('name')
    require(text(did) and did == did.strip(), 'id')
    require(text(name), 'name')
    device = {'id':did, 'name':name, 'model':row.get('model') or 'HomyCloud',
              'kind':'switch', 'entities':{}}
    entities = device['entities']
    if profile == 'switch':
        entities['switch'] = _entity('switch', '电源')
    elif profile.startswith('panel_'):
        for channel in range(1, int(profile[-1])+1):
            entities[f'switch_{channel}'] = _entity('switch', f'第 {channel} 路')
    elif profile == 'cover':
        flag = row.get('invert_position', False)
        require(type(flag) is bool, 'invert_position')
        device.update(kind='cover', invert_position=flag, query_keys=['percent_control','control'])
        entities['percent_control'] = _entity('cover','窗帘')
    else:
        device['kind'] = 'sensor'
        entities['temp_current'] = _entity('sensor','当前温度',device_class='temperature',
                                           unit_of_measurement='°C')
        if profile != 'temperature':
            ac = not profile.startswith('thermostat')
            target = profile != 'combo_no_target'
            modes = {'off':None, 'auto':None}
            if ac:
                modes = {'off':None, 'cool':'cold', 'heat':'heat', 'dry':'dry',
                         'fan_only':'fan', 'auto':'auto'}
            device.update(kind='climate',
                          hvac={'temperature':target,'mode':ac,'fan':ac,'modes':modes})
            entities['switch'] = _entity('switch','电源')
            entities['ac'] = _entity('climate','温控')
            keys = ['switch', 'temp_current']
            if target:
                keys.append('temp_set')
            if ac:
                keys += ['mode','level']
            if profile in ('thermostat_aux','thermostat_full','combo','combo_no_target'):
                if target:
                    entities['temp_set'] = _entity('sensor','目标温度',device_class='temperature',
                                                   unit_of_measurement='°C')
                if ac:
                    entities['mode'] = _entity('sensor','空调模式')
            if profile in ('ac_full','thermostat_aux','thermostat_full','combo','combo_no_target'):
                entities['switch_air'] = _entity('switch','新风电源')
                entities['switch_heating'] = _entity('switch','地暖电源')
                keys += ['switch_air','switch_heating']
            if profile in ('ac_full','thermostat_full','combo','combo_no_target'):
                entities['fan_speed_enum'] = _entity('select','新风风速',
                                                      options=['auto','low','middle','high'])
                entities['heating_temp_set_c'] = _entity('number','地暖温度',min=16,max=35,
                                                        step=1,unit_of_measurement='°C')
                keys += ['fan_speed_enum','heating_temp_set_c']
            device['query_keys'] = keys
    return device


def generate_inventory(source):
    require(isinstance(source, dict), 'root')
    require(set(source) <= {'partition','gateway','interface','devices'}, 'source fields')
    devices = source.get('devices')
    require(isinstance(devices,list) and devices, 'devices')
    result = {'schema_version':SCHEMA_VERSION, 'partition':source.get('partition'),
              'dds_xml':network_xml(source.get('gateway'),source.get('interface')), 'devices':[]}
    for index, row in enumerate(devices):
        try:
            result['devices'].append(expand_device(row))
        except InventoryError as exc:
            raise InventoryError(f'devices[{index}].{exc}') from None
    return validate_inventory(result)


def _capabilities(device):
    fields = frozenset((key, spec['component']) for key, spec in device['entities'].items())
    modes = device.get('hvac', {})
    return fields, tuple(bool(modes.get(key)) for key in ('temperature', 'mode', 'fan'))


def profile_coverage(config):
    """Offline coverage counts only. Never use structural similarity to grant control."""
    signatures = [_capabilities(expand_device({'id':'demo','name':'Demo','profile':profile}))
                  for profile in PROFILES]
    counts = [signatures.count(_capabilities(device)) for device in config['devices']]
    return {'unique':counts.count(1), 'unknown':counts.count(0),
            'ambiguous':sum(count > 1 for count in counts)}
