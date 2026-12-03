"""Client per le telecamere Vimtag / MIPC (interfaccia web "mipc", server MWS).

Il protocollo è ricostruito dal JavaScript della pagina web della telecamera:

1. ``cacs_dh_req``: scambio di chiavi Diffie-Hellman (primo e generatore fissi);
   la telecamera risponde con ``key_b2a`` e un ``lid``. Il segreto condiviso è
   il numero decimale ``key_b2a ** privata mod P`` scritto come stringa.
2. ``cacs_login_req``: utente (ID dispositivo) e password = DES-CBC
   (chiave = primi 8 byte di MD5(segreto), IV zero, senza padding) applicato
   all'MD5 della password in chiaro. Ogni richiesta porta un ``nid``: un
   codice firmato con MD5 che include un contatore, l'id di sessione e il segreto.
3. ``ccm_pic_get.jpg``: restituisce un fotogramma JPEG della sessione.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import secrets
from typing import Any
from urllib.parse import quote

import aiohttp

_LOGGER = logging.getLogger(__name__)

DH_PRIME = 791658605174853458830696113306796803
DH_GENERATOR = 5
_B64_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_."
_SESSION_ERRORS = (
    "accounts.nid.invalid",
    "accounts.sid.invalid",
    "accounts.lid.invalid",
    "InvalidSession",
)


class VimtagError(Exception):
    """Errore generico di comunicazione con la telecamera."""


class VimtagAuthError(VimtagError):
    """Utente o password non validi."""


# --- codifiche identiche a quelle della pagina web (mcodec) ------------------


def _enc_value(value: Any) -> bytes:
    """Come ``mcodec`` d(): numeri big-endian minimi, stringhe "0x.." in byte."""
    if value is None or value == "" or value == 0:
        return b""
    text = str(value)
    if text.startswith("0x"):
        digits = text[2:]
        out = bytearray()
        while digits:
            out.insert(0, int(digits[-2:], 16))
            digits = digits[:-2]
        return bytes(out)
    num = int(text)
    out = bytearray()
    for shift in (24, 16, 8, 0):
        if num >= 1 << shift:
            out.append((num >> shift) & 0xFF)
    return bytes(out)


def _b64(data: bytes) -> str:
    """Base64 senza padding con l'alfabeto della telecamera ("_" e ".")."""
    out = []
    for i in range(0, len(data), 3):
        chunk = data[i : i + 3]
        bits = len(chunk) * 8
        value = int.from_bytes(chunk, "big")
        for pos in range(0, bits, 6):
            shift = bits - pos - 6
            index = (value << -shift) if shift < 0 else (value >> shift)
            out.append(_B64_ALPHABET[index & 0x3F])
    return "".join(out)


def make_nid(seq: int, ident: Any, secret: str, kind: int) -> str:
    """Codice di sessione firmato (``mcodec.nid``)."""
    part_seq = _enc_value(seq)
    part_id = _enc_value(ident) if ident else b""
    part_kind = _enc_value(kind) if ident else b""
    header = b""
    if part_seq:
        header += bytes([64 + len(part_seq)]) + part_seq
    if part_id:
        header += bytes([96 + len(part_id)]) + part_id
    if part_kind:
        header += bytes([128 + len(part_kind)]) + part_kind
    secret_b = secret.encode("latin-1")
    signed = header + (bytes([len(secret_b)]) + secret_b if secret_b else b"")
    digest = hashlib.md5(signed).digest()
    return _b64(bytes([32 + len(digest)]) + digest + header)


def _des_cbc_zero_iv(key8: bytes, data: bytes) -> bytes:
    """DES-CBC con IV a zero e senza padding (TripleDES con chiave ripetuta)."""
    try:  # cryptography >= 43
        from cryptography.hazmat.decrepit.ciphers.algorithms import TripleDES
    except ImportError:  # pragma: no cover - versioni precedenti
        from cryptography.hazmat.primitives.ciphers.algorithms import TripleDES
    from cryptography.hazmat.primitives.ciphers import Cipher, modes

    encryptor = Cipher(TripleDES(key8 * 3), modes.CBC(b"\x00" * 8)).encryptor()
    return encryptor.update(data) + encryptor.finalize()


def encrypt_password(password: str, secret: str) -> str:
    """Password come la invia la pagina web: DES(MD5(password)) in esadecimale."""
    pass_md5 = bytes.fromhex(hashlib.md5(password.encode("utf-8")).hexdigest())
    key = bytes.fromhex(hashlib.md5(secret.encode("latin-1")).hexdigest())[:8]
    return _des_cbc_zero_iv(key, pass_md5).hex()


def _parse_message(text: str) -> dict[str, Any]:
    """Converte la risposta ``message({...});`` in dizionario."""
    match = re.search(r"message\((\{.*\})\)", text, re.S)
    if not match:
        raise VimtagError(f"Risposta inattesa: {text[:120]!r}")
    try:
        return json.loads(_js_to_json(match.group(1)))
    except ValueError as err:
        raise VimtagError(f"Risposta non leggibile: {err}") from err


def _js_to_json(src: str) -> str:
    """Mette tra virgolette le chiavi JS, senza toccare il contenuto delle stringhe."""
    out: list[str] = []
    i, n = 0, len(src)
    in_str = False
    while i < n:
        ch = src[i]
        if in_str:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(src[i + 1])
                i += 2
                continue
            if ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
            continue
        if ch.isalpha() or ch == "_":
            j = i
            while j < n and (src[j].isalnum() or src[j] == "_"):
                j += 1
            k = j
            while k < n and src[k].isspace():
                k += 1
            word = src[i:j]
            if k < n and src[k] == ":":
                out.append(f'"{word}"')
            else:
                out.append(word)
            i = j
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _result_reason(data: dict[str, Any]) -> str:
    res = data.get("ret") or data.get("result") or data.get("Result")
    if isinstance(res, str):
        return res
    if isinstance(res, dict):
        return str(res.get("reason") or res.get("sub") or res.get("code") or "")
    return ""


def flatten_params(obj: dict[str, Any]) -> list[tuple[str, Any]]:
    """Codifica un oggetto come la pagina web (``mcodec`` obj -> url).

    Chiavi di primo livello con prefisso "d", oggetti annidati "chiave=1" seguiti
    dai figli "chiave_figlio", liste "chiave__x_countz_=N" con gli elementi
    "chiave", "chiave_1", "chiave_2"...
    """
    out: list[tuple[str, Any]] = []

    def walk(name: str, value: Any) -> None:
        if isinstance(value, dict):
            out.append((name, 1))
            for key, child in value.items():
                walk(f"{name}_{key}", child)
        elif isinstance(value, (list, tuple)):
            out.append((f"{name}__x_countz_", len(value)))
            for index, child in enumerate(value):
                walk(name if index == 0 else f"{name}_{index}", child)
        elif value is not None:
            out.append((name, value))

    for key, value in obj.items():
        walk(f"d{key}", value)
    return out


def dev_info_props(data: dict[str, Any]) -> dict[str, str]:
    """Le proprietà "p" di ``ccm_dev_info_get`` come dizionario."""
    return {str(p.get("n")): str(p.get("v")) for p in data.get("p") or []}


def normalize_host(host: str) -> str:
    """Accetta anche "http://IP/" o "IP/qualcosa"."""
    return re.sub(r"^https?://", "", host.strip()).split("/")[0]


async def async_probe(
    session: aiohttp.ClientSession, host: str, timeout: float = 5
) -> dict[str, Any] | None:
    """Chiede ``ccm_info_get`` (non serve login): ID dispositivo, nome e firmware.

    Restituisce ``None`` se all'indirizzo non risponde una telecamera MIPC.
    """
    url = f"http://{normalize_host(host)}/ccm/ccm_info_get.js?hfrom_handle=1"
    try:
        async with session.get(
            url, timeout=aiohttp.ClientTimeout(total=timeout), allow_redirects=False
        ) as resp:
            if resp.status != 200:
                return None
            text = await resp.text(errors="replace")
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
        return None
    if "message(" not in text:
        return None
    try:
        data = _parse_message(text).get("data") or {}
    except VimtagError:
        return None
    if not isinstance(data, dict) or not data.get("sn"):
        return None
    return {
        "sn": str(data["sn"]),
        "nick": str(data.get("nick") or ""),
        "type": str(data.get("type") or ""),
        "ver": str(data.get("ver") or ""),
    }


async def async_discover(
    session: aiohttp.ClientSession,
    hosts: list[str],
    timeout: float = 1.5,
    parallel: int = 64,
) -> dict[str, dict[str, Any]]:
    """Cerca le telecamere MIPC fra gli indirizzi indicati: {ip: info}."""
    limit = asyncio.Semaphore(parallel)

    async def one(host: str) -> tuple[str, dict[str, Any] | None]:
        async with limit:
            return host, await async_probe(session, host, timeout)

    found: dict[str, dict[str, Any]] = {}
    for host, info in await asyncio.gather(*(one(h) for h in hosts)):
        if info:
            found[host] = info
    return found


class VimtagClient:
    """Sessione con una telecamera Vimtag/MIPC sulla rete locale."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        host: str,
        username: str,
        password: str,
    ) -> None:
        self._http = session
        self._host = normalize_host(host)
        self._user = username
        self._password = password
        self._secret = ""
        self._sid: Any = None
        self._seq = 0
        self._handle = secrets.randbelow(900000) + 100000
        self._lock = asyncio.Lock()
        # cresce a ogni nuovo login: l'ascolto eventi si riapre quando cambia
        self.session_generation = 0

    @property
    def device_id(self) -> str:
        return self._user

    def _next_handle(self) -> int:
        self._handle += 1
        return self._handle

    def _next_nid(self, ident: Any, kind: int) -> str:
        self._seq += 1
        return make_nid(self._seq, ident, self._secret, kind)

    async def _call(self, msg_type: str, params: list[tuple[str, Any]]) -> dict[str, Any]:
        query = "&".join(
            [f"hfrom_handle={self._next_handle()}"]
            + [f"{k}={quote(str(v), safe='._-')}" for k, v in params]
        )
        url = f"http://{self._host}/ccm/{msg_type}.js?{query}"
        try:
            async with self._http.get(url, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                text = await resp.text(errors="replace")
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            raise VimtagError(f"{msg_type}: {err}") from err
        return _parse_message(text).get("data") or {}

    async def login(self) -> None:
        """Esegue scambio chiavi + login e apre una sessione."""
        async with self._lock:
            await self._login_locked()

    async def _login_locked(self) -> None:
        private = secrets.randbits(64) | 1
        public = pow(DH_GENERATOR, private, DH_PRIME)
        dh = await self._call(
            "cacs_dh_req",
            [
                ("dbnum_prime", DH_PRIME),
                ("droot_num", DH_GENERATOR),
                ("dkey_a2b", public),
                ("dtid", 0),
            ],
        )
        if _result_reason(dh):
            raise VimtagError(f"Scambio chiavi rifiutato: {_result_reason(dh)}")
        self._secret = str(pow(int(dh["key_b2a"]), private, DH_PRIME))
        lid = dh.get("lid")
        self._seq = 0
        login = await self._call(
            "cacs_login_req",
            [
                ("dlid", lid),
                ("dnid", self._next_nid(lid, 2)),
                ("duser", self._user),
                ("dpass", encrypt_password(self._password, self._secret)),
                ("dsession_req", 1),
                ("dparam__x_countz_", 1),
                ("dparam", 1),
                ("dparam_name", "spv"),
                ("dparam_value", "v1"),
            ],
        )
        reason = _result_reason(login)
        if reason:
            if "pass" in reason or "user" in reason:
                raise VimtagAuthError(reason)
            raise VimtagError(f"Login rifiutato: {reason}")
        self._sid = login.get("sid")
        self.session_generation += 1
        seq = login.get("seq")
        if seq is not None:
            self._seq = int(str(seq), 16) if str(seq).startswith("0x") else int(seq)
        _LOGGER.debug("Sessione Vimtag aperta su %s", self._host)

    async def _ensure_session(self) -> None:
        if self._sid is None:
            await self._login_locked()

    async def async_request(
        self, msg_type: str, body: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Richiesta con sessione (``sess.nid``/``sess.sn``); rifà il login se scaduta."""
        async with self._lock:
            for _attempt in range(2):
                await self._ensure_session()
                obj: dict[str, Any] = {
                    "sess": {"nid": self._next_nid(self._sid, 0), "sn": self._user}
                }
                obj.update(body or {})
                data = await self._call(msg_type, flatten_params(obj))
                reason = _result_reason(data)
                if not reason:
                    return data
                if reason in _SESSION_ERRORS:
                    self._sid = None
                    continue
                raise VimtagError(f"{msg_type}: {reason}")
            raise VimtagError(f"{msg_type}: sessione non valida")

    async def async_get_info(self) -> dict[str, Any]:
        """Informazioni base (non richiede sessione): utile come controllo di vita."""
        return await self._call("ccm_info_get", [])

    async def async_get_stream_url(self, proto: str = "rtmp", token: str = "p0") -> str:
        """Indirizzo dello streaming dal vivo aperto su richiesta (es. rtmp://IP:7010/...)."""
        data = await self.async_request(
            "ccm_play",
            {
                "setup": {"stream": "RTP_Unicast", "trans": {"proto": proto}},
                "token": token,
            },
        )
        url = (data.get("uri") or {}).get("url") or ""
        if not url:
            raise VimtagError("La telecamera non ha fornito un indirizzo di streaming")
        return url

    # --- eventi (coda messaggi della telecamera) -----------------------------

    async def async_events_open(self) -> str:
        """Crea la coda messaggi e si iscrive agli eventi; restituisce l'id coda."""
        created = await self._call("mmq_create", [("dtimeout", 30000)])
        qid = created.get("qid")
        if not qid:
            raise VimtagError(f"mmq_create: {_result_reason(created) or 'nessuna coda'}")
        async with self._lock:
            await self._ensure_session()
            query = [("hqid", qid), ("dsess", 1), ("dsess_nid", self._next_nid(self._sid, 0))]
            sub = await self._call("ccm_subscribe", query)
        if _result_reason(sub):
            raise VimtagError(f"ccm_subscribe: {_result_reason(sub)}")
        return str(qid)

    async def async_events_pick(
        self, qid: str, timeout_ms: int = 60000
    ) -> list[dict[str, Any]] | None:
        """Attende (long-poll) i messaggi della coda; None se la coda va riaperta."""
        query = "&".join(
            [
                f"hfrom_handle={self._next_handle()}",
                f"hqid={qid}",
                f"dqid={qid}",
                f"dtimeout={timeout_ms}",
            ]
        )
        url = f"http://{self._host}/ccm/mmq_pick.js?{query}"
        try:
            async with self._http.get(
                url, timeout=aiohttp.ClientTimeout(total=timeout_ms / 1000 + 30)
            ) as resp:
                text = await resp.text(errors="replace")
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            raise VimtagError(f"mmq_pick: {err}") from err
        match = re.search(r'type:"([^"]+)"', text)
        msg_type = match.group(1) if match else ""
        message = _parse_message(text)
        data = message.get("data") or {}
        if msg_type == "ccm_msg":
            return list(data.get("items") or [])
        _LOGGER.debug("mmq_pick senza messaggi: %s", text[:200])
        if _result_reason(data):
            raise VimtagError(f"mmq_pick: {_result_reason(data)}")
        # "mmq_pick_ack": attesa scaduta, la telecamera chiude la coda
        return None

    async def async_ptz_move(self, x: int, y: int, speed: int = 30) -> None:
        """Movimento relativo (come le frecce della pagina web: passo 12)."""
        async with self._lock:
            for _attempt in range(2):
                await self._ensure_session()
                data = await self._call(
                    "ccm_ptz_ctl",
                    [
                        ("dsess", 1),
                        ("dsess_nid", self._next_nid(self._sid, 0)),
                        ("dsess_sn", self._user),
                        ("dtrans", 1),
                        ("dtrans_pan_tilt", 1),
                        ("dtrans_pan_tilt_x", x),
                        ("dtrans_pan_tilt_y", y),
                        ("dspeed", 1),
                        ("dspeed_pan_tilt", 1),
                        ("dspeed_pan_tilt_x", speed),
                        ("dspeed_pan_tilt_y", speed),
                    ],
                )
                reason = _result_reason(data)
                if not reason:
                    return
                if reason in _SESSION_ERRORS:
                    self._sid = None
                    continue
                raise VimtagError(f"Movimento rifiutato: {reason}")
            raise VimtagError("Movimento non riuscito")

    async def async_get_snapshot(self, token: str = "p0") -> bytes:
        """Restituisce un fotogramma JPEG; rifà il login se la sessione è scaduta."""
        async with self._lock:
            for attempt in range(2):
                await self._ensure_session()
                url = (
                    f"http://{self._host}/ccm/ccm_pic_get.jpg?hfrom_handle=887330"
                    f"&dsess=1&dsess_nid={self._next_nid(self._sid, 0)}"
                    f"&dsess_sn={quote(self._user)}&dtoken={token}_xxxxxxxxxx"
                )
                try:
                    async with self._http.get(
                        url, timeout=aiohttp.ClientTimeout(total=10)
                    ) as resp:
                        body = await resp.read()
                except (aiohttp.ClientError, asyncio.TimeoutError) as err:
                    raise VimtagError(f"ccm_pic_get: {err}") from err
                if body[:2] == b"\xff\xd8":
                    return body
                text = body[:300].decode("utf-8", "replace")
                _LOGGER.debug("Fotogramma non valido (tentativo %s): %r", attempt + 1, text)
                if any(err in text for err in _SESSION_ERRORS):
                    self._sid = None  # sessione davvero scaduta: nuovo login
                    continue
                # risposta vuota (telecamera occupata): niente nuovo login, che
                # farebbe perdere l'iscrizione agli eventi
                break
            raise VimtagError("La telecamera non ha restituito un'immagine")
