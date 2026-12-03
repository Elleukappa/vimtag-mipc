"""Lettura periodica delle impostazioni e ascolto degli eventi della telecamera."""

from __future__ import annotations

import asyncio
from datetime import timedelta
import logging
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .client import VimtagClient, VimtagError, dev_info_props
from .const import DOMAIN, EVENT_TYPE, signal_event

_LOGGER = logging.getLogger(__name__)

# richiesta -> chiave nel dizionario dei dati
_QUERIES: dict[str, tuple[str, dict[str, Any] | None]] = {
    "dev_info": ("ccm_dev_info_get", None),
    "alert_dev": ("ccm_alert_dev_get", None),
    "alert_action": ("ccm_alert_action_get", None),
    "disk": ("ccm_disk_get", None),
    "img": ("ccm_img_get", {"token": "vs0"}),
    "misc": ("ccm_misc_get", None),
    "osd": ("ccm_osd_get", None),
    "speaker": ("ccm_speaker_get", {"token": "ao0"}),
    "mic": ("ccm_mic_get", None),
}


class VimtagCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Stato della telecamera aggiornato ogni minuto."""

    def __init__(self, hass: HomeAssistant, client: VimtagClient) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_{client.device_id}",
            update_interval=timedelta(seconds=60),
        )
        self.client = client
        self._last_props: dict[str, Any] = {}

    async def _async_update_data(self) -> dict[str, Any]:
        data: dict[str, Any] = {}
        errors = 0
        for key, (msg_type, body) in _QUERIES.items():
            try:
                data[key] = await self.client.async_request(msg_type, body)
            except VimtagError as err:
                errors += 1
                _LOGGER.debug("%s non disponibile: %s", msg_type, err)
        if errors == len(_QUERIES):
            raise UpdateFailed("La telecamera non risponde")
        _LOGGER.debug(
            "Allarmi: alert_dev=%s alert_action=%s",
            data.get("alert_dev"), data.get("alert_action"),
        )
        data["props"] = dev_info_props(data.get("dev_info") or {})
        # lo stato movimento letto ogni minuto fa da rete di sicurezza agli eventi
        async_dispatcher_send(
            self.hass,
            signal_event(self.client.device_id),
            {"type": "device", "code": "poll", "props": data["props"]},
        )
        return data

    async def async_sync_sound_source(self, audio_level: int | None = None) -> bool:
        """Allinea l'allarme alla sensibilità del suono.

        La telecamera segnala i rumori solo se "sound" è fra le sorgenti
        dell'azione ``motion_alert``: si aggiunge con sensibilità > 0 e si
        toglie con 0. Restituisce True se la configurazione è cambiata.
        """
        data = self.data or {}
        if audio_level is None:
            conf = (data.get("alert_dev") or {}).get("conf") or {}
            if "audio_level" not in conf:
                return False
            audio_level = int(conf["audio_level"])
        alert_action = data.get("alert_action") or {}
        actions = alert_action.get("actions") or []
        wanted = audio_level > 0
        changed = False
        new_actions = []
        for action in actions:
            action = {k: v for k, v in action.items() if k != "ret"}
            if action.get("token") == "motion_alert":
                devs = [
                    dev for src in action.get("srcs") or [] for dev in src.get("devs") or []
                ] or ["motion"]
                if wanted and "sound" not in devs:
                    devs.append("sound")
                    changed = True
                elif not wanted and "sound" in devs:
                    devs.remove("sound")
                    changed = True
                action["srcs"] = [{"devs": devs}]
            new_actions.append(action)
        if not changed:
            return False
        body: dict[str, Any] = {
            "enable": alert_action.get("enable", 1),
            "actions": new_actions,
        }
        if alert_action.get("sch"):
            body["sch"] = alert_action["sch"]
        await self.client.async_request("ccm_alert_action_set", body)
        _LOGGER.debug("Sorgente suono dell'allarme %s", "aggiunta" if wanted else "tolta")
        return True

    def _handle_item(self, item: dict[str, Any]) -> None:
        code = str(item.get("code") or "")
        kind = str(item.get("type") or "")
        props = dev_info_props(item) if item.get("p") else {}
        changed = {
            k: v for k, v in props.items() if self._last_props.get(k) != v
        }
        source = None
        if kind == "alert" and "motion" in code.lower():
            # l'allarme "motion_alert" ha due sorgenti (movimento e suono):
            # col movimento vero la telecamera manda prima s.motion=start,
            # un avviso senza movimento in corso viene dal microfono
            source = "motion" if self._last_props.get("s.motion") == "start" else "sound"
            _LOGGER.debug("Avviso Vimtag (%s): %s", source, item)
        if props:
            self._last_props = props
        _LOGGER.debug(
            "Evento Vimtag: %s/%s movimento=%s allarme=%s cambiati=%s",
            kind, code, props.get("s.motion"), props.get("s.alert"), changed,
        )
        if props and self.data is not None:
            # l'evento "device/info" porta lo stato completo: aggiorna anche i sensori
            self.async_set_updated_data({**self.data, "props": props})
        payload = {
            "device_id": self.client.device_id,
            "type": kind,
            "code": code,
            "date": item.get("date"),
            "motion": props.get("s.motion"),
            "alert": props.get("s.alert"),
            "source": source,
        }
        self.hass.bus.async_fire(EVENT_TYPE, payload)
        async_dispatcher_send(
            self.hass, signal_event(self.client.device_id), {**payload, "props": props}
        )

    async def async_listen_events(self) -> None:
        """Ascolta la coda messaggi della telecamera finché l'integrazione è attiva."""
        while True:
            pause = 15
            try:
                qid = await self.client.async_events_open()
                generation = self.client.session_generation
                _LOGGER.debug("Ascolto eventi Vimtag (coda %s)", qid)
                while True:
                    if self.client.session_generation != generation:
                        _LOGGER.debug("Nuova sessione: rinnovo l'iscrizione agli eventi")
                        pause = 1
                        break
                    items = await self.client.async_events_pick(qid)
                    if items is None:
                        # coda chiusa dalla telecamera (attesa scaduta): se ne crea
                        # una nuova, come fa la pagina web
                        _LOGGER.debug("Coda eventi %s chiusa, la riapro", qid)
                        pause = 1
                        break
                    for item in items:
                        self._handle_item(item)
            except asyncio.CancelledError:
                raise
            except VimtagError as err:
                _LOGGER.debug("Ascolto eventi interrotto: %s (riprovo tra 15 s)", err)
            except Exception:  # noqa: BLE001 - il ciclo non deve morire
                _LOGGER.exception("Errore inatteso nell'ascolto eventi Vimtag")
            await asyncio.sleep(pause)
