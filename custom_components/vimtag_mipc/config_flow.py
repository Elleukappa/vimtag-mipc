"""Configurazione da interfaccia: ricerca in rete, indirizzo e password."""

from __future__ import annotations

from collections.abc import Mapping
import ipaddress
import logging
from typing import Any

import voluptuous as vol

from homeassistant.components import network
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_HOST, CONF_NAME, CONF_PASSWORD
from homeassistant.core import callback
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .client import (
    VimtagAuthError,
    VimtagClient,
    VimtagError,
    async_discover,
    async_probe,
    normalize_host,
)
from .const import (
    CONF_DEVICE_ID,
    CONF_FPS,
    CONF_MOTION_OFF,
    CONF_STREAM_PROTO,
    DEFAULT_FPS,
    DEFAULT_MOTION_OFF,
    DEFAULT_STREAM_PROTO,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)

CONF_CAMERA = "camera"
MANUAL = "manual"
# reti più grandi di /22 (oltre 1022 indirizzi): si cerca solo nella /24 dell'HA
_MAX_SCAN_PREFIX = 22

_PASSWORD = selector.TextSelector(
    selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
)


async def _scan_hosts(hass) -> list[str]:
    """Indirizzi delle reti IPv4 locali di Home Assistant da interrogare."""
    hosts: list[str] = []
    try:
        adapters = await network.async_get_adapters(hass)
    except Exception:  # noqa: BLE001 - la ricerca è solo un aiuto
        return hosts
    for adapter in adapters:
        if not adapter.get("enabled"):
            continue
        for ipv4 in adapter.get("ipv4") or []:
            address = ipv4.get("address")
            prefix = int(ipv4.get("network_prefix") or 24)
            if not address:
                continue
            if prefix < _MAX_SCAN_PREFIX:
                prefix = 24
            net = ipaddress.ip_network(f"{address}/{prefix}", strict=False)
            if net.is_loopback or net.is_link_local:
                continue
            hosts.extend(str(ip) for ip in net.hosts() if str(ip) != address)
    return list(dict.fromkeys(hosts))


class VimtagConfigFlow(ConfigFlow, domain=DOMAIN):
    """Aggiunge una telecamera Vimtag / MIPC."""

    VERSION = 1

    def __init__(self) -> None:
        self._found: dict[str, dict[str, Any]] = {}
        self._host = ""
        self._info: dict[str, Any] = {}

    async def _test(self, host: str, device_id: str, password: str) -> str | None:
        client = VimtagClient(async_get_clientsession(self.hass), host, device_id, password)
        try:
            await client.login()
        except VimtagAuthError:
            return "invalid_auth"
        except VimtagError:
            return "cannot_connect"
        try:
            await client.async_get_snapshot()
        except VimtagError as err:
            # alcune telecamere (es. babytone f300 v5.4.x) rispondono a
            # ccm_pic_get con un payload vuoto: il resto funziona comunque
            _LOGGER.warning("Snapshot non disponibile su %s: %s", host, err)
        return None

    async def _create(
        self, host: str, info: dict[str, Any], name: str, password: str
    ) -> ConfigFlowResult | str:
        """Prova il login e crea la voce; in caso di errore restituisce il codice."""
        await self.async_set_unique_id(info["sn"].lower())
        self._abort_if_unique_id_configured(updates={CONF_HOST: host})
        error = await self._test(host, info["sn"], password)
        if error:
            return error
        return self.async_create_entry(
            title=name.strip() or info.get("nick") or info["sn"],
            data={CONF_HOST: host, CONF_DEVICE_ID: info["sn"], CONF_PASSWORD: password},
        )

    # --- ricerca in rete ------------------------------------------------------

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            choice = user_input[CONF_CAMERA]
            if choice == MANUAL:
                return await self.async_step_manual()
            self._host = choice
            self._info = self._found[choice]
            return await self.async_step_camera()

        configured = {e.unique_id for e in self._async_current_entries()}
        hosts = await _scan_hosts(self.hass)
        found = await async_discover(async_get_clientsession(self.hass), hosts)
        self._found = {
            ip: info for ip, info in found.items() if info["sn"].lower() not in configured
        }
        _LOGGER.debug("Telecamere trovate: %s (già configurate escluse)", self._found)
        if not self._found:
            return await self.async_step_manual()
        options = [
            selector.SelectOptionDict(
                value=ip, label=f"{info.get('nick') or info['sn']} ({ip})"
            )
            for ip, info in sorted(
                self._found.items(), key=lambda kv: ipaddress.ip_address(kv[0])
            )
        ]
        options.append(selector.SelectOptionDict(value=MANUAL, label=MANUAL))
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_CAMERA, default=options[0]["value"]): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=options,
                            mode=selector.SelectSelectorMode.LIST,
                            translation_key="camera",
                        )
                    )
                }
            ),
            description_placeholders={"count": str(len(self._found))},
        )

    async def async_step_camera(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Telecamera trovata: chiede solo nome e password."""
        errors: dict[str, str] = {}
        if user_input is not None:
            result = await self._create(
                self._host, self._info, user_input[CONF_NAME], user_input[CONF_PASSWORD]
            )
            if not isinstance(result, str):
                return result
            errors["base"] = result
        return self.async_show_form(
            step_id="camera",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_NAME, default=self._info.get("nick") or "Telecamera"
                    ): str,
                    vol.Required(CONF_PASSWORD): _PASSWORD,
                }
            ),
            errors=errors,
            description_placeholders={
                "host": self._host,
                "device_id": self._info.get("sn", ""),
                "firmware": self._info.get("ver", ""),
            },
        )

    # --- inserimento a mano ---------------------------------------------------

    async def async_step_manual(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            host = normalize_host(user_input[CONF_HOST])
            info = await async_probe(async_get_clientsession(self.hass), host)
            if info is None:
                errors["base"] = "not_found"
            else:
                result = await self._create(
                    host, info, user_input.get(CONF_NAME) or "", user_input[CONF_PASSWORD]
                )
                if not isinstance(result, str):
                    return result
                errors["base"] = result
        defaults = user_input or {}
        return self.async_show_form(
            step_id="manual",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_HOST, default=defaults.get(CONF_HOST, "")): str,
                    vol.Required(CONF_PASSWORD): _PASSWORD,
                    vol.Optional(CONF_NAME, default=defaults.get(CONF_NAME, "")): str,
                }
            ),
            errors=errors,
        )

    # --- nuovo indirizzo IP ---------------------------------------------------

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            host = normalize_host(user_input[CONF_HOST])
            info = await async_probe(async_get_clientsession(self.hass), host)
            if info is None:
                errors["base"] = "not_found"
            elif info["sn"].lower() != (entry.unique_id or "").lower():
                errors["base"] = "wrong_camera"
            else:
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_HOST: host}
                )
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=vol.Schema(
                {vol.Required(CONF_HOST, default=entry.data.get(CONF_HOST, "")): str}
            ),
            errors=errors,
        )

    # --- password cambiata ----------------------------------------------------

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            error = await self._test(
                entry.data[CONF_HOST], entry.data[CONF_DEVICE_ID], user_input[CONF_PASSWORD]
            )
            if error is None:
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_PASSWORD: user_input[CONF_PASSWORD]}
                )
            errors["base"] = error
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_PASSWORD): _PASSWORD}),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry) -> OptionsFlow:
        return VimtagOptionsFlow()


class VimtagOptionsFlow(OptionsFlow):
    """Opzioni della telecamera: FPS vista a immagini, durata movimento e protocollo streaming."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        opts = self.config_entry.options
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_FPS, default=opts.get(CONF_FPS, DEFAULT_FPS)
                    ): selector.NumberSelector(
                        selector.NumberSelectorConfig(
                            min=0.5, max=5, step=0.5, mode=selector.NumberSelectorMode.SLIDER
                        )
                    ),
                    vol.Required(
                        CONF_MOTION_OFF, default=opts.get(CONF_MOTION_OFF, DEFAULT_MOTION_OFF)
                    ): selector.NumberSelector(
                        selector.NumberSelectorConfig(
                            min=5, max=300, step=5, mode=selector.NumberSelectorMode.BOX,
                            unit_of_measurement="s",
                        )
                    ),
                    vol.Required(
                        CONF_STREAM_PROTO,
                        default=opts.get(CONF_STREAM_PROTO, DEFAULT_STREAM_PROTO),
                    ): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=[
                                selector.SelectOptionDict(value="rtmp", label="RTMP"),
                                selector.SelectOptionDict(value="rtsp", label="RTSP"),
                            ],
                            mode=selector.SelectSelectorMode.LIST,
                        )
                    ),
                }
            ),
        )
