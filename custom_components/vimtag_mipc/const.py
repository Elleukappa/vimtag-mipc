"""Costanti dell'integrazione Vimtag / MIPC."""

DOMAIN = "vimtag_mipc"
CONF_DEVICE_ID = "device_id"
CONF_FPS = "fps"
DEFAULT_FPS = 2.0
CONF_MOTION_OFF = "motion_off_delay"
DEFAULT_MOTION_OFF = 10
CONF_STREAM_PROTO = "stream_proto"
DEFAULT_STREAM_PROTO = "rtmp"
EVENT_TYPE = "vimtag_mipc_event"


def signal_event(device_id: str) -> str:
    """Segnale interno per gli eventi di una telecamera."""
    return f"{DOMAIN}_event_{device_id.lower()}"
