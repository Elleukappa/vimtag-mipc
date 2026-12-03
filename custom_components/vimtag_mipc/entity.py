"""Base comune per le entità della telecamera."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import VimtagCoordinator


class VimtagEntity(CoordinatorEntity[VimtagCoordinator]):
    """Entità legata al dispositivo telecamera."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: VimtagCoordinator, key: str) -> None:
        super().__init__(coordinator)
        device_id = coordinator.client.device_id.lower()
        self._attr_translation_key = key
        self._attr_unique_id = f"{device_id}_{key}"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, device_id)})

    def section(self, name: str) -> dict:
        return (self.coordinator.data or {}).get(name) or {}
