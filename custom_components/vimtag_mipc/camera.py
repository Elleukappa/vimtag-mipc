"""Entità telecamera: fotogrammi JPEG e vista dal vivo MJPEG a bassa frequenza."""

from __future__ import annotations

import asyncio
import logging

from aiohttp import web

from homeassistant.components.camera import Camera, CameraEntityFeature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import VimtagConfigEntry
from .client import VimtagClient, VimtagError
from .const import CONF_FPS, DEFAULT_FPS, DOMAIN

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: VimtagConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([VimtagCamera(entry, entry.runtime_data.client)])


class VimtagCamera(Camera):
    """Telecamera Vimtag / MIPC."""

    _attr_has_entity_name = True
    _attr_name = None
    _attr_supported_features = CameraEntityFeature.STREAM

    async def stream_source(self) -> str | None:
        """Video dal vivo vero (RTMP aperto su richiesta dalla telecamera)."""
        try:
            return await self._client.async_get_stream_url("rtmp")
        except VimtagError as err:
            _LOGGER.debug("Streaming non disponibile: %s", err)
            return None

    def __init__(self, entry: VimtagConfigEntry, client: VimtagClient) -> None:
        super().__init__()
        self._client = client
        self._entry = entry
        self._attr_unique_id = client.device_id.lower()
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, client.device_id.lower())},
            name=entry.title,
            manufacturer="Vimtag",
            model="MIPC",
            serial_number=client.device_id,
        )
        self._last_image: bytes | None = None

    @property
    def available(self) -> bool:
        # segue la lettura periodica (ogni 60 s), non il singolo fotogramma:
        # una foto fallita (es. durante l'avvio) non deve rendere la telecamera
        # non disponibile, altrimenti le plance smettono di chiedere immagini
        return self._entry.runtime_data.coordinator.last_update_success

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            self._entry.runtime_data.coordinator.async_add_listener(
                self.async_write_ha_state
            )
        )

    @property
    def frame_interval(self) -> float:
        return 1 / float(self._entry.options.get(CONF_FPS, DEFAULT_FPS))

    async def async_camera_image(
        self, width: int | None = None, height: int | None = None
    ) -> bytes | None:
        try:
            self._last_image = await self._client.async_get_snapshot()
        except VimtagError as err:
            _LOGGER.debug("Fotogramma non disponibile: %s", err)
        return self._last_image

    async def handle_async_mjpeg_stream(
        self, request: web.Request
    ) -> web.StreamResponse | None:
        """Vista dal vivo: invia fotogrammi JPEG in sequenza (multipart MJPEG)."""
        response = web.StreamResponse()
        response.content_type = "multipart/x-mixed-replace;boundary=--frameboundary"
        await response.prepare(request)
        try:
            while True:
                image = await self.async_camera_image()
                if image:
                    await response.write(
                        b"--frameboundary\r\nContent-Type: image/jpeg\r\n"
                        + f"Content-Length: {len(image)}\r\n\r\n".encode()
                        + image
                        + b"\r\n"
                    )
                await asyncio.sleep(self.frame_interval)
        except (ConnectionResetError, asyncio.CancelledError):
            pass
        return response
