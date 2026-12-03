"""Test del client (protocollo MIPC) senza Home Assistant."""

from __future__ import annotations

import asyncio
import importlib.util
from pathlib import Path
import sys

import aiohttp
from aiohttp import web

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / "custom_components" / "vimtag_mipc"

_spec = importlib.util.spec_from_file_location("vimtag_client", PKG / "client.py")
client = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = client
_spec.loader.exec_module(client)


def test_des_known_answer() -> None:
    # vettore classico DES: chiave 133457799BBCDFF1, testo 0123456789ABCDEF
    out = client._des_cbc_zero_iv(
        bytes.fromhex("133457799BBCDFF1"), bytes.fromhex("0123456789ABCDEF")
    )
    assert out.hex().upper() == "85E813540F0AB405"


def test_encrypt_password_shape() -> None:
    enc = client.encrypt_password("segreta", "123456789")
    assert len(enc) == 32 and int(enc, 16) >= 0
    assert enc == client.encrypt_password("segreta", "123456789")
    assert enc != client.encrypt_password("segreta", "987654321")


def test_parse_message_braces_inside_strings() -> None:
    text = 'message({type:"ccm_info_get_ack",data:{sn:"abc",mvar:"{x:1}",n:2}});'
    data = client._parse_message(text)["data"]
    assert data == {"sn": "abc", "mvar": "{x:1}", "n": 2}


def test_flatten_params_nested_and_lists() -> None:
    params = dict(
        client.flatten_params(
            {"sess": {"nid": "N", "sn": "S"}, "actions": [{"token": "a"}, {"token": "b"}]}
        )
    )
    assert params["dsess"] == 1
    assert params["dsess_nid"] == "N"
    assert params["dsess_sn"] == "S"
    assert params["dactions"] == 1 and params["dactions__x_countz_"] == 2


def test_make_nid_alphabet_and_signature() -> None:
    nid = client.make_nid(1, 12345, "999", 2)
    assert set(nid) <= set(client._B64_ALPHABET)
    assert nid == client.make_nid(1, 12345, "999", 2)
    assert nid != client.make_nid(1, 12345, "998", 2)


def test_normalize_host() -> None:
    assert client.normalize_host(" http://192.168.1.5/?0 ") == "192.168.1.5"
    assert client.normalize_host("10.0.0.2:8080/x") == "10.0.0.2:8080"


async def _with_fake_camera(handler, check) -> None:
    app = web.Application()
    app.router.add_get("/ccm/ccm_info_get.js", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    try:
        async with aiohttp.ClientSession() as session:
            await check(session, f"127.0.0.1:{port}")
    finally:
        await runner.cleanup()


def test_probe_and_discover() -> None:
    async def camera(_request):
        return web.Response(
            text='message({type:"ccm_info_get_ack",data:{ret:{code:""},type:"IPC",'
            'sn:"1abcdef",nick:"Cam",ver:"v5.1"}});'
        )

    async def check(session, host):
        info = await client.async_probe(session, host)
        assert info == {"sn": "1abcdef", "nick": "Cam", "type": "IPC", "ver": "v5.1"}
        found = await client.async_discover(session, [host, "127.0.0.1:9"], timeout=1)
        assert list(found) == [host]

    asyncio.run(_with_fake_camera(camera, check))


def test_probe_rejects_other_devices() -> None:
    async def router(_request):
        return web.Response(text="<html>FRITZ!Box</html>")

    async def check(session, host):
        assert await client.async_probe(session, host) is None

    asyncio.run(_with_fake_camera(router, check))
