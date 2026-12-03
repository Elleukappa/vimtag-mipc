"""Interruttori: immagine capovolta e data/ora in sovraimpressione."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import VimtagConfigEntry
from .client import VimtagError
from .entity import VimtagEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: VimtagConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data.coordinator
    async_add_entities(
        [
            VimtagFlip(coordinator, "flip"),
            VimtagOsdTime(coordinator, "osd_time"),
            VimtagAlarm(coordinator, "alarm"),
        ]
    )


class _Base(VimtagEntity, SwitchEntity):
    _attr_entity_category = EntityCategory.CONFIG

    async def _apply(self, on: bool) -> None:
        raise NotImplementedError

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._run(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._run(False)

    async def _run(self, on: bool) -> None:
        try:
            await self._apply(on)
        except VimtagError as err:
            raise HomeAssistantError(f"Impostazione non accettata: {err}") from err
        await self.coordinator.async_refresh()


class VimtagFlip(_Base):
    _attr_icon = "mdi:flip-vertical"

    @property
    def is_on(self) -> bool | None:
        info = self.section("misc").get("info") or {}
        return bool(info.get("flip")) if "flip" in info else None

    async def _apply(self, on: bool) -> None:
        info = self.section("misc").get("info") or {}
        await self.coordinator.client.async_request(
            "ccm_misc_set",
            {"info": {"flip": 1 if on else 0, "power_freq": info.get("power_freq", 1)}},
        )


class VimtagOsdTime(_Base):
    _attr_icon = "mdi:clock-outline"

    @property
    def is_on(self) -> bool | None:
        osd = self.section("osd").get("osd") or {}
        date = osd.get("date") or {}
        if not date:
            return None
        return bool(date.get("date_enable") or date.get("time_enable"))

    async def _apply(self, on: bool) -> None:
        osd = self.section("osd").get("osd") or {}
        date = osd.get("date") or {}
        await self.coordinator.client.async_request(
            "ccm_osd_set",
            {
                "osd": {
                    "text": osd.get("text", ""),
                    "text_enable": osd.get("text_enable", 0),
                    "week": osd.get("week", 1),
                    "date": {
                        "format": date.get("format", "YYYY-MM-DD"),
                        "date_enable": 1 if on else 0,
                        "enable_12h": date.get("enable_12h", 0),
                        "time_enable": 1 if on else 0,
                    },
                }
            },
        )


class VimtagAlarm(_Base):
    """Azioni di allarme della telecamera (avviso, foto e registrazione al movimento)."""

    _attr_icon = "mdi:shield-alert"
    _attr_entity_category = None

    @property
    def is_on(self) -> bool | None:
        data = self.section("alert_action")
        return bool(data.get("enable")) if "enable" in data else None

    async def _apply(self, on: bool) -> None:
        data = self.section("alert_action")
        actions = data.get("actions") or [
            {
                "token": "motion_alert",
                "enable": 1,
                "name": "motion_alert",
                "srcs": [{"devs": ["motion"]}],
                "io_out_enable": 1,
                "snapshot_enable": 1,
                "record_enable": 1,
                "snapshot_interval": 0,
                "pre_record_time": 3,
                "io_alert_time": 0,
            }
        ]
        await self.coordinator.client.async_request(
            "ccm_alert_action_set", {"enable": 1 if on else 0, "actions": actions}
        )
