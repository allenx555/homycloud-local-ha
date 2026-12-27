"""Create or import a local inventory, verify a query and confirm in read-only mode."""
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import DOMAIN, NAME
from .inventory import InventoryError, validate_inventory, validate_partition
from .profiles import PROFILES, expand_device, network_xml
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
                self._config = {'partition':user_input['partition'].strip(), 'dds_xml':xml, 'devices':[]}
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
                    options=list(PROFILES), translation_key='profile')),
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
                'entities':str(sum(len(d['entities']) for d in self._config['devices']))})

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return HomyOptionsFlow(config_entry)


class HomyOptionsFlow(config_entries.OptionsFlow):
    def __init__(self, entry):
        self._entry = entry

    async def async_step_init(self, user_input=None):
        errors = {}
        coordinator = getattr(self._entry, 'runtime_data', None)
        if user_input is not None:
            enabled = user_input['enable_control']
            if not enabled:
                return self.async_create_entry(title='', data={'enable_control':False})
            if not coordinator or not coordinator.data.get('online'):
                errors['base'] = 'cannot_connect'
            else:
                return self.async_create_entry(title='', data={
                    'enable_control':True, 'inventory_digest':fingerprint(coordinator.config)})
        enabled = bool(coordinator and not coordinator.read_only)
        return self.async_show_form(step_id='init', data_schema=vol.Schema({
            vol.Required('enable_control', default=enabled):bool,
        }), errors=errors)
