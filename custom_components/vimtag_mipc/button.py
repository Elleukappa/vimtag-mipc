"""Pulsanti: movimento (pan/tilt) e riavvio della telecamera."""

from __future__ import annotations

from homeassistant.components.button import ButtonDeviceClass, ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import VimtagConfigEntry
from .client import VimtagClient, VimtagError
from .const import DOMAIN

STEP = 12
# chiave, x, y, icona
MOVES = (
    ("ptz_up", 0, STEP, "mdi:arrow-up-bold"),
    ("ptz_down", 0, -STEP, "mdi:arrow-down-bold"),
    ("ptz_left", -STEP, 0, "mdi:arrow-left-bold"),
    ("ptz_right", STEP, 0, "mdi:arrow-right-bold"),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: VimtagConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    client = entry.runtime_data.client
    entities: list[ButtonEntity] = [
        VimtagMoveButton(client, key, x, y, icon) for key, x, y, icon in MOVES
    ]
    entities.append(VimtagRebootButton(client))
    async_add_entities(entities)


class _Base(ButtonEntity):
    _attr_has_entity_name = True

    def __init__(self, client: VimtagClient, key: str) -> None:
        self._client = client
        self._attr_translation_key = key
        self._attr_unique_id = f"{client.device_id.lower()}_{key}"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, client.device_id.lower())})


class VimtagMoveButton(_Base):
    """Sposta la telecamera di un passo."""

    def __init__(self, client: VimtagClient, key: str, x: int, y: int, icon: str) -> None:
        super().__init__(client, key)
        self._x = x
        self._y = y
        self._attr_icon = icon

    async def async_press(self) -> None:
        try:
            await self._client.async_ptz_move(self._x, self._y)
        except VimtagError as err:
            raise HomeAssistantError(f"La telecamera non si è mossa: {err}") from err


class VimtagRebootButton(_Base):
    """Riavvia la telecamera."""

    _attr_device_class = ButtonDeviceClass.RESTART
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, client: VimtagClient) -> None:
        super().__init__(client, "reboot")

    async def async_press(self) -> None:
        try:
            await self._client.async_request("ccm_reboot")
        except VimtagError as err:
            raise HomeAssistantError(f"Riavvio non riuscito: {err}") from err
