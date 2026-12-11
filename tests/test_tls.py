"""Built-in HTTPS: own CA + server certificate, served directly; clients trust the CA once."""
import socket
import ssl

import aiohttp
from aiohttp import web

from disnuts import tls
from disnuts.client import ca_fingerprint_of, ssl_for
from disnuts.config import ServerConfig
from disnuts.server import create_app


def test_cert_is_reused_and_covers_extra_names(tmp_path):
    d = tmp_path / "tls"
    crt, key, made = tls.ensure_server_cert(d, ["10.8.0.1", "disnuts.home"])
    assert made and (d / "ca.crt").exists() and (d / "ca.key").exists()
    _, _, made_again = tls.ensure_server_cert(d, ["10.8.0.1"])
    assert not made_again                                   # same names: keep the cert
    ca_before = (d / "ca.crt").read_bytes()
    _, _, remade = tls.ensure_server_cert(d, ["10.9.9.9"])
    assert remade and (d / "ca.crt").read_bytes() == ca_before   # new name: new cert, same CA
    from cryptography import x509
    names = tls._cert_names(x509.load_pem_x509_certificate(crt.read_bytes()))
    assert {"10.9.9.9", "127.0.0.1", "localhost"} <= names


def test_fingerprints_match(tmp_path):
    d = tmp_path / "tls"
    tls.ensure_ca(d)
    assert tls.ca_fingerprint(d) == ca_fingerprint_of((d / "ca.crt").read_text())


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


async def test_https_server_with_own_ca(tmp_path):
    cfg = ServerConfig(data_dir=tmp_path / "data", low_priority=False)
    ctx = tls.ssl_context(cfg.tls_dir)
    app = create_app(cfg, sweep_seconds=0.2)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    port = _free_port()
    site = web.TCPSite(runner, "127.0.0.1", port, ssl_context=ctx)
    await site.start()
    try:
        url = f"https://127.0.0.1:{port}"
        # an untrusting client is refused...
        async with aiohttp.ClientSession() as s:
            try:
                await s.get(url + "/api/health")
                raise AssertionError("should not verify without the CA")
            except aiohttp.ClientConnectorCertificateError:
                pass
        # ...the CA is downloadable, and trusting it makes HTTPS verify (also by "localhost")
        async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(ssl=False)) as s:
            pem = await (await s.get(url + "/ca.crt")).text()
        assert pem == (cfg.tls_dir / "ca.crt").read_text()
        for u in (url, f"https://localhost:{port}"):
            async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(ssl=ssl_for(pem))) as s:
                r = await s.get(u + "/api/health")
                assert r.status == 200 and (await r.json())["ok"]
    finally:
        await runner.cleanup()


async def test_ca_download_404_when_https_off(aiohttp_client, tmp_path):
    cli = await aiohttp_client(create_app(ServerConfig(data_dir=tmp_path / "d", low_priority=False)))
    assert (await cli.get("/ca.crt")).status == 404
