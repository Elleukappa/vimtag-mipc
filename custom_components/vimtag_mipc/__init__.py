"""Integrazione per telecamere Vimtag / MIPC senza RTSP né ONVIF."""

from __future__ import annotations

from dataclasses import dataclass
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PASSWORD, Platform
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.exceptions import (
    ConfigEntryAuthFailed,
    ConfigEntryNotReady,
    ServiceValidationError,
    Unauthorized,
)
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType
import voluptuous as vol

from .client import VimtagAuthError, VimtagClient, VimtagError
from .const import CONF_DEVICE_ID, DOMAIN
from .coordinator import VimtagCoordinator

_LOGGER = logging.getLogger(__name__)

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.CAMERA,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
]


@dataclass
class VimtagData:
    """Oggetti condivisi dalle entità di una telecamera."""

    client: VimtagClient
    coordinator: VimtagCoordinator


type VimtagConfigEntry = ConfigEntry[VimtagData]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Servizi dell'integrazione (validi per tutte le telecamere)."""
    _register_request_service(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: VimtagConfigEntry) -> bool:
    """Apre la sessione con la telecamera e crea le entità."""
    client = VimtagClient(
        async_get_clientsession(hass),
        entry.data[CONF_HOST],
        entry.data[CONF_DEVICE_ID],
        entry.data[CONF_PASSWORD],
    )
    try:
        await client.login()
    except VimtagAuthError as err:
        raise ConfigEntryAuthFailed(str(err)) from err
    except VimtagError as err:
        raise ConfigEntryNotReady(str(err)) from err

    coordinator = VimtagCoordinator(hass, client)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = VimtagData(client, coordinator)
    try:
        # telecamera appena aggiunta: se la sensibilità suono è > 0 la sorgente
        # "sound" deve essere nell'allarme, altrimenti il sensore Suono non scatta
        if await coordinator.async_sync_sound_source():
            await coordinator.async_refresh()
    except VimtagError as err:
        _LOGGER.debug("Allineamento suono non riuscito: %s", err)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_create_background_task(
        hass, coordinator.async_listen_events(), f"vimtag_events_{client.device_id}"
    )
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


def _register_request_service(hass: HomeAssistant) -> None:
    """Servizio diagnostico (solo amministratori): richiesta grezza alla telecamera."""
    if hass.services.has_service(DOMAIN, "request"):
        return

    async def _request(call: ServiceCall) -> dict:
        if call.context.user_id:
            user = await hass.auth.async_get_user(call.context.user_id)
            if user is None or not user.is_admin:
                raise Unauthorized(context=call.context)
        entries = [
            e for e in hass.config_entries.async_loaded_entries(DOMAIN)
            if not call.data.get("device_id")
            or e.data[CONF_DEVICE_ID].lower() == call.data["device_id"].lower()
        ]
        if not entries:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="camera_not_found"
            )
        client = entries[0].runtime_data.client
        try:
            data = await client.async_request(call.data["msg_type"], call.data.get("body"))
        except VimtagError as err:
            return {"error": str(err)}
        return {"data": data}

    hass.services.async_register(
        DOMAIN,
        "request",
        _request,
        vol.Schema(
            {
                vol.Required("msg_type"): str,
                vol.Optional("body"): dict,
                vol.Optional("device_id"): str,
            }
        ),
        supports_response=SupportsResponse.ONLY,
    )


async def _async_reload(hass: HomeAssistant, entry: VimtagConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: VimtagConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
