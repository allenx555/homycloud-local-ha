"""Control is granted to individual HA entities, bound to this exact inventory."""
from dataclasses import dataclass
import hashlib
import json

from .runtime import fingerprint


@dataclass(frozen=True)
class Control:
    did: str
    entity: str
    label: str
    keys: frozenset[str]


def _keys(device, key, component):
    if component == 'cover':
        return {'percent_control', 'control'}
    if component == 'climate':
        caps = device['hvac']
        return {'switch'} | {prop for prop, option in (
            ('mode','mode'),('level','fan'),('temp_set','temperature')) if caps.get(option)}
    if component in ('switch', 'number', 'select'):
        return {key}
    return set()


def controls(config):
    """Persist opaque identifiers. Local labels disambiguate duplicate device names."""
    result = {}
    for index, device in enumerate(config['devices'], 1):
        did = device['id']
        for key, spec in device['entities'].items():
            platform = spec['component']
            keys = _keys(device,key,platform)
            if not keys:
                continue
            token = hashlib.sha256(json.dumps([did,key,platform]).encode()).hexdigest()
            label = f"{index}. {device['name']} · {spec['name']} ({platform} / {key})"
            result[token] = Control(did, key, label, frozenset(keys))
    return result


def granted(config, options):
    selected = options.get('allowed_controls')
    if (options.get('enable_control') is not True or not isinstance(selected,list)
            or not selected or options.get('inventory_digest') != fingerprint(config)):
        return frozenset()
    choices = controls(config)
    if any(not isinstance(token,str) or token not in choices for token in selected):
        return frozenset()
    return frozenset((choices[token].did, choices[token].entity, key)
                     for token in selected for key in choices[token].keys)
