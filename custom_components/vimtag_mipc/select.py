"""Modalità giorno/notte."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import VimtagConfigEntry
from .client import VimtagError
from .entity import VimtagEntity

OPTIONS = ["auto", "day", "night"]


async def async_setup_entry(
    hass: HomeAssistant,
    entry: VimtagConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([VimtagDayNight(entry.runtime_data.coordinator, "day_night")])


class VimtagDayNight(VimtagEntity, SelectEntity):
    _attr_options = OPTIONS
    _attr_icon = "mdi:theme-light-dark"
    _attr_entity_category = EntityCategory.CONFIG

    @property
    def current_option(self) -> str | None:
        mode = (self.section("img").get("conf") or {}).get("mode") or "auto"
        return mode if mode in OPTIONS else "auto"

    async def async_select_option(self, option: str) -> None:
        conf = self.section("img").get("conf") or {}
        body = {
            "brightness": conf.get("brightness", 50),
            "contrast": conf.get("contrast", 60),
            "color_saturation": conf.get("color_saturation", 70),
            "sharpness": conf.get("sharpness", 6),
            "mode": option,
        }
        try:
            await self.coordinator.client.async_request(
                "ccm_img_set", {"token": "vs0", "conf": body}
            )
        except VimtagError as err:
            raise HomeAssistantError(f"Modalità non accettata: {err}") from err
        await self.coordinator.async_refresh()
