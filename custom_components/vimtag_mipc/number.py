"""Regolazioni numeriche: sensibilità movimento, audio, immagine."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.number import NumberEntity, NumberEntityDescription, NumberMode
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import VimtagConfigEntry
from .client import VimtagClient, VimtagError
from .entity import VimtagEntity


def _alert_conf(data: dict[str, Any]) -> dict[str, Any]:
    return (data.get("alert_dev") or {}).get("conf") or {}


def _img_conf(data: dict[str, Any]) -> dict[str, Any]:
    return (data.get("img") or {}).get("conf") or {}


def _mic_conf(data: dict[str, Any]) -> dict[str, Any]:
    confs = (data.get("mic") or {}).get("conf") or []
    return confs[0] if confs else {}


async def _set_alert(client: VimtagClient, data: dict[str, Any], field: str, value: int) -> None:
    # la telecamera azzera i campi non inviati (es. audio_level): si rimanda
    # tutta la configurazione letta, cambiando solo il campo richiesto
    body = {
        "io_in_mode": "Open",
        "io_out_mode": "Open",
        "motion_level": 90,
        "motion_level_night": 90,
        **_alert_conf(data),
    }
    body[field] = value
    await client.async_request("ccm_alert_dev_set", {"conf": body})


async def _set_img(client: VimtagClient, data: dict[str, Any], field: str, value: int) -> None:
    conf = _img_conf(data)
    body = {
        "brightness": 50,
        "contrast": 60,
        "color_saturation": 70,
        "sharpness": 6,
        **conf,
        "mode": conf.get("mode") or "auto",
    }
    body[field] = value
    await client.async_request("ccm_img_set", {"token": "vs0", "conf": body})


async def _set_speaker(client: VimtagClient, data: dict[str, Any], _f: str, value: int) -> None:
    await client.async_request(
        "ccm_speaker_set",
        {"conf": {"token": "ao0", "level": value}, "force_persistence": 1},
    )


async def _set_mic(client: VimtagClient, data: dict[str, Any], _f: str, value: int) -> None:
    conf = _mic_conf(data)
    await client.async_request(
        "ccm_mic_set",
        {
            "conf": {
                "entity": conf.get("entity") or {},
                "token": conf.get("token", "dev3"),
                "silent": conf.get("silent", 0),
                "level": value,
            },
            "force_persistence": 1,
        },
    )


@dataclass(frozen=True, kw_only=True)
class VimtagNumberDescription(NumberEntityDescription):
    field: str
    read: Callable[[dict[str, Any]], Any]
    write: Callable[[VimtagClient, dict[str, Any], str, int], Awaitable[None]]


NUMBERS = (
    VimtagNumberDescription(
        key="motion_level", field="motion_level", icon="mdi:motion-sensor",
        native_min_value=0, native_max_value=100, native_step=5,
        entity_category=EntityCategory.CONFIG,
        read=lambda d: _alert_conf(d).get("motion_level"), write=_set_alert,
    ),
    VimtagNumberDescription(
        key="motion_level_night", field="motion_level_night", icon="mdi:motion-sensor",
        native_min_value=0, native_max_value=100, native_step=5,
        entity_category=EntityCategory.CONFIG,
        read=lambda d: _alert_conf(d).get("motion_level_night"), write=_set_alert,
    ),
    VimtagNumberDescription(
        key="audio_level", field="audio_level", icon="mdi:ear-hearing",
        native_min_value=0, native_max_value=100, native_step=5,
        entity_category=EntityCategory.CONFIG,
        read=lambda d: _alert_conf(d).get("audio_level"), write=_set_alert,
    ),
    VimtagNumberDescription(
        key="speaker_volume", field="level", icon="mdi:volume-high",
        native_min_value=0, native_max_value=100, native_step=5,
        entity_category=EntityCategory.CONFIG,
        read=lambda d: ((d.get("speaker") or {}).get("conf") or {}).get("level"),
        write=_set_speaker,
    ),
    VimtagNumberDescription(
        key="mic_level", field="level", icon="mdi:microphone",
        native_min_value=0, native_max_value=100, native_step=5,
        entity_category=EntityCategory.CONFIG,
        read=lambda d: _mic_conf(d).get("level"), write=_set_mic,
    ),
    VimtagNumberDescription(
        key="brightness", field="brightness", icon="mdi:brightness-6",
        native_min_value=0, native_max_value=100, native_step=1,
        entity_category=EntityCategory.CONFIG,
        read=lambda d: _img_conf(d).get("brightness"), write=_set_img,
    ),
    VimtagNumberDescription(
        key="contrast", field="contrast", icon="mdi:contrast-box",
        native_min_value=0, native_max_value=100, native_step=1,
        entity_category=EntityCategory.CONFIG,
        read=lambda d: _img_conf(d).get("contrast"), write=_set_img,
    ),
    VimtagNumberDescription(
        key="saturation", field="color_saturation", icon="mdi:palette",
        native_min_value=0, native_max_value=100, native_step=1,
        entity_category=EntityCategory.CONFIG,
        read=lambda d: _img_conf(d).get("color_saturation"), write=_set_img,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: VimtagConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data.coordinator
    async_add_entities(VimtagNumber(coordinator, desc) for desc in NUMBERS)


class VimtagNumber(VimtagEntity, NumberEntity):
    entity_description: VimtagNumberDescription
    _attr_mode = NumberMode.SLIDER

    def __init__(self, coordinator, description: VimtagNumberDescription) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> float | None:
        value = self.entity_description.read(self.coordinator.data or {})
        return float(value) if value is not None else None

    async def async_set_native_value(self, value: float) -> None:
        desc = self.entity_description
        try:
            await desc.write(
                self.coordinator.client, self.coordinator.data or {}, desc.field, int(value)
            )
            if desc.field == "audio_level":
                # con 0 il suono si spegne del tutto, sopra si riattiva nell'allarme
                await self.coordinator.async_sync_sound_source(int(value))
        except VimtagError as err:
            raise HomeAssistantError(f"Impostazione non accettata: {err}") from err
        await self.coordinator.async_refresh()
