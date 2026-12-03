"""Sensori di stato della telecamera."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import VimtagConfigEntry
from .entity import VimtagEntity


def _boot_time(data: dict[str, Any]) -> datetime | None:
    text = (data.get("props") or {}).get("t_boot", "")
    try:  # "2026-12-03 14:24:40.000-00:00"
        boot = datetime.strptime(text[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    # senza internet (NTP) alcune telecamere ripartono dal 1970: ora non valida
    return boot if boot.year >= 2001 else None


def _wifi(data: dict[str, Any]) -> int | None:
    value = (data.get("props") or {}).get("s.wifq")
    return int(value) if value and value.isdigit() else None


def _sd(data: dict[str, Any]) -> str | None:
    disks = (data.get("disk") or {}).get("disks") or []
    return str(disks[0].get("stat")) if disks else None


@dataclass(frozen=True, kw_only=True)
class VimtagSensorDescription(SensorEntityDescription):
    value: Callable[[dict[str, Any]], Any]


SENSORS = (
    VimtagSensorDescription(
        key="wifi_quality",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:wifi",
        value=_wifi,
    ),
    VimtagSensorDescription(
        key="last_boot",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        value=_boot_time,
    ),
    VimtagSensorDescription(
        key="sd_card",
        icon="mdi:sd",
        entity_category=EntityCategory.DIAGNOSTIC,
        value=_sd,
    ),
    VimtagSensorDescription(
        key="firmware",
        icon="mdi:chip",
        entity_category=EntityCategory.DIAGNOSTIC,
        value=lambda d: (d.get("dev_info") or {}).get("img_ver"),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: VimtagConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data.coordinator
    async_add_entities(VimtagSensor(coordinator, desc) for desc in SENSORS)


class VimtagSensor(VimtagEntity, SensorEntity):
    entity_description: VimtagSensorDescription

    def __init__(self, coordinator, description: VimtagSensorDescription) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self):
        return self.entity_description.value(self.coordinator.data or {})
