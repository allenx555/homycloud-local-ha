"""Create or import a local inventory, verify a query and confirm in read-only mode."""
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import DOMAIN, NAME
from .inventory import SCHEMA_VERSION, InventoryError, validate_inventory, validate_partition
from .permissions import can_authorize, controls
from .profiles import PROFILES, expand_device, network_xml
from .reconfigure import change_counts, entity_keys, prepare_change, save_change
from .protocol.native import NativeError
from .protocol.probe import ProbeError, probe_inventory
from .runtime import fingerprint, inventory_path, load_runtime, save_new

DEFAULT_PATH = 'homycloud_local/inventory.json'


def _read(root, relative):
    return load_runtime(inventory_path(root, relative))


def _new_path(root, relative):
    if inventory_path(root, relative).exists():
        raise FileExistsError


def _store(root, relative, config, create):
    path = inventory_path(root, relative)
    if create:
        save_new(path, config)
    elif fingerprint(load_runtime(path)) != fingerprint(config):
        raise InventoryError('inventory changed')


def _error(exc):
    if isinstance(exc, (NativeError, ProbeError)):
        return str(exc), ''
    if isinstance(exc, InventoryError):
        return 'invalid_field', str(exc)
    if isinstance(exc, FileExistsError):
        return 'already_exists', ''
    return 'invalid_inventory', ''


class HomyConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self):
        self._relative = DEFAULT_PATH
        self._create = False
        self._config = None
        self._report = None

    async def async_step_user(self, user_input=None):
        if self._async_current_entries():
            return self.async_abort(reason='single_instance_allowed')
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()
        errors, field = {}, ''
        if user_input is not None:
            self._relative = user_input['inventory_path'].strip()
            self._create = user_input.get('create_inventory', False)
            try:
                root = self.hass.config.config_dir
                if self._create:
                    await self.hass.async_add_executor_job(_new_path, root, self._relative)
                    return await self.async_step_gateway()
                self._config = await self.hass.async_add_executor_job(_read, root, self._relative)
                return await self.async_step_verify()
            except (OSError, ValueError, RuntimeError) as exc:
                errors['base'], field = _error(exc)
        return self.async_show_form(
            step_id='user', data_schema=vol.Schema({
                vol.Required('inventory_path', default=self._relative):str,
                vol.Required('create_inventory', default=self._create):bool,
            }), errors=errors, description_placeholders={'field':field})

    async def async_step_gateway(self, user_input=None):
        errors, field = {}, ''
        if user_input is not None:
            try:
                xml = network_xml(user_input['gateway'].strip(), user_input.get('interface','').strip())
                validate_partition(user_input['partition'].strip())
                self._config = {'schema_version':SCHEMA_VERSION, 'partition':user_input['partition'].strip(),
                                'dds_xml':xml, 'devices':[]}
                return await self.async_step_device()
            except InventoryError as exc:
                errors['base'], field = _error(exc)
        return self.async_show_form(
            step_id='gateway', data_schema=vol.Schema({
                vol.Required('gateway'):str,
                vol.Optional('interface'):str,
                vol.Required('partition'):selector.TextSelector(
                    selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)),
            }), errors=errors, description_placeholders={'field':field})

    async def async_step_device(self, user_input=None):
        errors, field = {}, ''
        if user_input is not None:
            try:
                row = dict(user_input)
                more = row.pop('add_another',False)
                device = expand_device(row)
                updated = dict(self._config, devices=[*self._config['devices'],device])
                self._config = validate_inventory(updated)
                if more:
                    return await self.async_step_device()
                return await self.async_step_verify()
            except InventoryError as exc:
                errors['base'], field = _error(exc)
        return self.async_show_form(
            step_id='device', data_schema=vol.Schema({
                vol.Required('id'):str, vol.Required('name'):str,
                vol.Required('profile'):selector.SelectSelector(selector.SelectSelectorConfig(
                    options=['by_model',*PROFILES], translation_key='profile')),
                vol.Optional('model'):str,
                vol.Required('invert_position', default=False):bool,
                vol.Required('add_another', default=False):bool,
            }), errors=errors, description_placeholders={
                'field':field, 'count':str(len(self._config['devices']))})

    async def async_step_verify(self, user_input=None):
        if user_input is not None and user_input.get('start_over'):
            self._config = None
            return await self.async_step_user()
        try:
            self._report = await self.hass.async_add_executor_job(probe_inventory, self._config)
        except (NativeError, ProbeError) as exc:
            return self.async_show_form(
                step_id='verify', data_schema=vol.Schema({
                    vol.Required('start_over', default=False):bool,
                }), errors={'base':str(exc)})
        return await self.async_step_confirm()

    async def async_step_confirm(self, user_input=None):
        errors, field = {}, ''
        if user_input is not None:
            self._abort_if_unique_id_configured()
            if user_input.get('start_over'):
                self._config = None
                return await self.async_step_user()
            try:
                await self.hass.async_add_executor_job(
                    _store, self.hass.config.config_dir, self._relative, self._config, self._create)
            except (OSError, ValueError, RuntimeError) as exc:
                errors['base'], field = _error(exc)
            else:
                return self.async_create_entry(title=NAME, data={
                    'inventory_path':self._relative, 'enable_control':False,
                    'verified_inventory':fingerprint(self._config)})
        return self.async_show_form(
            step_id='confirm', data_schema=vol.Schema({
                vol.Required('start_over', default=False):bool,
            }), errors=errors, description_placeholders={
                'field':field, 'configured':str(self._report.configured),
                'matched':str(self._report.matched), 'attributes':str(self._report.attributes),
                'missing':str(self._report.requested_fields - self._report.attributes),
                'queried':str(self._report.queried_devices),
                'entities':str(sum(len(d['entities']) for d in self._config['devices']))})

    async def async_step_reconfigure(self, user_input=None):
        entry = self._get_reconfigure_entry()
        errors, field = {}, ''
        if user_input is not None:
            self._relative = user_input['inventory_path'].strip()
            try:
                self._config, self._original = await self.hass.async_add_executor_job(
                    prepare_change, self.hass.config.config_dir, self._relative,
                    user_input.get('gateway','').strip())
                return await self.async_step_apply()
            except (OSError, ValueError, RuntimeError) as exc:
                errors['base'], field = _error(exc)
        return self.async_show_form(
            step_id='reconfigure', data_schema=vol.Schema({
                vol.Required('inventory_path',default=entry.data['inventory_path']):str,
                vol.Optional('gateway'):str,
            }), errors=errors, description_placeholders={'field':field})

    async def async_step_apply(self, user_input=None):
        entry = self._get_reconfigure_entry()
        errors, field = {}, ''
        coordinator = getattr(entry, 'runtime_data', None)
        after = entity_keys(self._config)
        counts = (change_counts(coordinator.config, self._config) if coordinator else
                  dict.fromkeys(('added', 'removed', 'renamed', 'changed'), '?'))
        if user_input is not None:
            if user_input.get('start_over'):
                return await self.async_step_reconfigure()
            try:
                return await self._apply_change(entry)
            except (OSError, ValueError, RuntimeError) as exc:
                errors['base'], field = _error(exc)
        return self.async_show_form(
            step_id='apply', data_schema=vol.Schema({
                vol.Required('start_over', default=False):bool,
            }), errors=errors, description_placeholders={
                'field':field, 'count':str(len(after)),
                **{key:str(value) for key,value in counts.items()}})

    async def _apply_change(self, entry):
        manager = self.hass.config_entries
        loaded = entry.state == config_entries.ConfigEntryState.LOADED
        # Both clients use domain 2031. Never open a second participant with a
        # different network configuration while the original is still active.
        if loaded and not await manager.async_unload(entry.entry_id):
            raise ProbeError('busy')
        try:
            await self.hass.async_add_executor_job(probe_inventory,self._config)
            target = await self.hass.async_add_executor_job(
                save_change, self.hass.config.config_dir, self._relative, self._original, self._config)
            return self.async_update_reload_and_abort(
                entry, data_updates={'inventory_path':target, 'enable_control':False,
                                     'verified_inventory':fingerprint(self._config)},
                options={'enable_control':False})
        except BaseException:
            if loaded:
                await manager.async_setup(entry.entry_id)
            raise

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return HomyOptionsFlow(config_entry)


class HomyOptionsFlow(config_entries.OptionsFlow):
    def __init__(self, entry):
        self._entry = entry
        self._presented = None

    async def async_step_init(self, user_input=None):
        errors = {}
        coordinator = getattr(self._entry, 'runtime_data', None)
        choices = controls(coordinator.config) if coordinator else {}
        enabled = bool(coordinator and not coordinator.read_only)
        digest = fingerprint(coordinator.config) if coordinator else None
        selected = [token for token, item in choices.items() if enabled and any(
            (item.did, item.entity, key) in coordinator.grants for key in item.keys)]
        covers = {token for token, item in choices.items() if item.platform == 'cover'}
        if user_input is not None:
            if not user_input['enable_control']:
                return self.async_create_entry(title='', data={'enable_control':False})
            requested = user_input.get('allowed_controls', [])
            if digest != self._presented:
                errors['base'] = 'inventory_changed'
            elif not requested or any(key not in choices for key in requested):
                errors['base'] = 'select_controls'
            elif covers.intersection(requested) and not user_input.get('confirm_cover_direction'):
                errors['base'] = 'confirm_cover_direction'
            elif not coordinator or any(
                    not can_authorize(choices[key], coordinator.data)
                    for key in requested if key not in selected):
                errors['base'] = 'cannot_connect'
            else:
                return self.async_create_entry(title='', data={
                    'enable_control':True, 'inventory_digest':digest,
                    'cover_direction_confirmed':bool(covers.intersection(requested)),
                    'allowed_controls':sorted(set(requested))})
        self._presented = digest
        schema = {vol.Required('enable_control', default=enabled):bool}
        if choices:
            schema[vol.Optional('allowed_controls',default=selected)] = selector.SelectSelector(
                selector.SelectSelectorConfig(multiple=True, options=[
                    {'value':token, 'label':control.label} for token,control in choices.items()]))
        if covers:
            schema[vol.Optional('confirm_cover_direction', default=False)] = bool
        return self.async_show_form(step_id='init', data_schema=vol.Schema(schema), errors=errors)
