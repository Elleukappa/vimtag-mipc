"""Movimento e suono rilevati dalla telecamera (dagli eventi in tempo reale)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_call_later

from . import VimtagConfigEntry
from .const import CONF_MOTION_OFF, DEFAULT_MOTION_OFF, DOMAIN, signal_event

# chiave, classe, parole che devono comparire nel codice dell'evento
SENSORS = (
    ("motion", BinarySensorDeviceClass.MOTION, ("motion",)),
    ("sound", BinarySensorDeviceClass.SOUND, ("sound", "audio", "voice")),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: VimtagConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    device_id = entry.runtime_data.client.device_id
    off_delay = int(entry.options.get(CONF_MOTION_OFF, DEFAULT_MOTION_OFF))
    async_add_entities(
        VimtagEventSensor(device_id, key, cls, words, off_delay)
        for key, cls, words in SENSORS
    )


class VimtagEventSensor(BinarySensorEntity):
    """Si accende all'evento e si spegne dopo qualche secondo senza nuovi eventi."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(
        self, device_id: str, key: str, cls: BinarySensorDeviceClass, words, off_delay: int
    ) -> None:
        self._device_id = device_id
        self._words = words
        self._off_delay = off_delay
        self._cancel_off: CALLBACK_TYPE | None = None
        self._attr_translation_key = key
        self._attr_device_class = cls
        self._attr_is_on = False
        self._attr_unique_id = f"{device_id.lower()}_{key}"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, device_id.lower())})
        self._attr_extra_state_attributes: dict[str, Any] = {}

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, signal_event(self._device_id), self._handle_event
            )
        )

    @callback
    def _handle_event(self, payload: dict[str, Any]) -> None:
        props = payload.get("props") or {}
        key = self._attr_translation_key
        source = payload.get("source")
        if source is not None:
            # avviso "motion_alert": il coordinatore ha già capito se viene
            # dal movimento o dal microfono
            if source == key and not (self._attr_is_on and self._cancel_off is None):
                # (se è già acceso da s.motion=start lo spegnerà s.motion=stop)
                self._set_on(f"{payload.get('code')} ({source})", hold=True)
            return
        state_key = f"s.{key}"  # es. "s.motion"
        if state_key in props:
            # stato inviato dalla telecamera: "start" quando inizia, "stop" quando finisce
            if props[state_key] == "start":
                self._set_on(f"{state_key}=start", hold=False)
            elif self._attr_is_on and self._cancel_off is None:
                # finito: resta acceso ancora qualche secondo, poi si spegne
                self._cancel_off = async_call_later(
                    self.hass, self._off_delay, self._turn_off
                )
            return
        code = str(payload.get("code") or "").lower()
        if any(word in code for word in self._words):
            # avviso singolo (es. "motion_alert"): acceso per qualche secondo
            self._set_on(code, hold=True)

    @callback
    def _set_on(self, reason: str, hold: bool) -> None:
        if self._cancel_off:
            self._cancel_off()
            self._cancel_off = None
        if hold:
            self._cancel_off = async_call_later(self.hass, self._off_delay, self._turn_off)
        changed = not self._attr_is_on
        self._attr_is_on = True
        if changed or hold:
            self._attr_extra_state_attributes = {
                "ultimo_evento": reason,
                "ora_evento": datetime.now().isoformat(timespec="seconds"),
            }
            self.async_write_ha_state()

    @callback
    def _turn_off(self, _now) -> None:
        self._cancel_off = None
        self._attr_is_on = False
        self.async_write_ha_state()

    async def async_will_remove_from_hass(self) -> None:
        if self._cancel_off:
            self._cancel_off()
