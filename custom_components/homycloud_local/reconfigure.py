"""Prepare a new path or IP without mutating the existing private file."""
from copy import deepcopy
from pathlib import Path
from uuid import uuid4
from xml.etree import ElementTree as ET

from .inventory import InventoryError, require, validate_inventory
from .profiles import lan_address
from .runtime import fingerprint, inventory_path, load_runtime, save_new


def change_gateway(config, gateway):
    """Only replace a single unambiguous CT peer, preserving the interface and ports."""
    gateway = lan_address(gateway, 'gateway')
    config = deepcopy(config)
    root = ET.fromstring(config['dds_xml'])
    peers = [n for n in root.iter() if n.tag.rsplit('}',1)[-1] == 'Peer']
    require(len(peers) == 1 and 'Address' in peers[0].attrib, 'dds_xml.Peer')
    previous = peers[0].get('Address')
    lan_address(previous, 'dds_xml.Peer')
    require(all(n.get('address') != gateway for n in root.iter()
                if n.tag.rsplit('}',1)[-1]=='NetworkInterface'), 'gateway')
    peers[0].set('Address',gateway)
    config['dds_xml'] = ET.tostring(root,encoding='unicode')
    radio = config.get('zigbee_readback')
    if radio and radio.get('host') == previous:
        radio['host'] = gateway
    return validate_inventory(config)


def prepare_change(root, relative, gateway):
    path = inventory_path(root,relative)
    config = load_runtime(path)
    original = fingerprint(config)
    if gateway:
        config = change_gateway(config,gateway)
    return config, original


def save_change(root, relative, original, config):
    path = inventory_path(root,relative)
    if fingerprint(load_runtime(path)) != original:
        raise InventoryError('inventory changed')
    if original == fingerprint(config):
        return relative
    # Keep the previous file byte for byte so a resident can return to it.
    target = path.with_name(f'inventory-{uuid4().hex[:12]}.json')
    save_new(target,config)
    return target.relative_to(Path(root).resolve()).as_posix()


def entity_keys(config):
    return {(d['id'], key, spec['component'])
            for d in config['devices'] for key,spec in d['entities'].items()}


def change_counts(previous, current):
    """Preview only totals. Do not expose names, addresses or device IDs."""
    def index(config):
        return {(d['id'], key, spec['component']): (
            (d['name'], spec['name']),
            ({k:v for k,v in spec.items() if k != 'name'},
             d.get('invert_position', False) if spec['component']=='cover' else None,
             d.get('hvac') if spec['component']=='climate' else None),
        ) for d in config['devices'] for key,spec in d['entities'].items()}

    before, after = index(previous), index(current)
    common = before.keys() & after.keys()
    return {
        'added': len(after.keys() - before.keys()),
        'removed': len(before.keys() - after.keys()),
        'renamed': sum(before[k][0] != after[k][0] for k in common),
        'changed': sum(before[k][1] != after[k][1] for k in common),
    }
