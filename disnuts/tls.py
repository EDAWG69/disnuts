"""Built-in HTTPS: Disnuts makes its own little certificate authority (CA) and server certificate.

No outside service is involved. On the first `disnuts serve`:
  data/tls/ca.key, ca.crt          the server's own CA (10 years). Devices trust ca.crt once.
  data/tls/server.key, server.crt  the HTTPS certificate, signed by that CA, for every name/IP
                                   this machine answers on (plus `tls_hosts` in server.toml).
The server certificate is remade automatically when the name/IP list changes or it gets close
to expiry; the CA stays the same, so devices never need to trust anything again.

Get ca.crt onto a device: https://<server>:<port>/ca.crt (click through the warning once), or
`disnuts ca --out disnuts-ca.crt` on the host and copy the file.
"""
from __future__ import annotations

import datetime as dt
import ipaddress
import os
import socket
import ssl
from pathlib import Path

CA_DAYS = 3650
CERT_DAYS = 397          # browsers dislike longer-lived server certificates
RENEW_DAYS = 30


def _crypto():
    try:
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
    except ImportError as e:   # pragma: no cover
        raise SystemExit("Built-in HTTPS needs the 'cryptography' package (pip install cryptography), "
                         "or run with --http.") from e
    return x509, hashes, serialization, ec, ExtendedKeyUsageOID, NameOID


def local_names() -> set[str]:
    """Names and addresses this machine answers on (no lookups outside the machine)."""
    names = {"localhost", "127.0.0.1", "::1"}
    host = socket.gethostname()
    if host:
        names.add(host.lower())
    try:
        for info in socket.getaddrinfo(host, None):
            names.add(info[4][0].split("%")[0])
    except OSError:
        pass
    try:   # the address of the default route (a UDP "connect" sends nothing)
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        names.add(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    return {n for n in names if n and not n.startswith("fe80")}


def _san(names):
    x509 = _crypto()[0]
    out = []
    for n in sorted(names):
        try:
            out.append(x509.IPAddress(ipaddress.ip_address(n)))
        except ValueError:
            out.append(x509.DNSName(n))
    return out


def _now():
    return dt.datetime.now(dt.timezone.utc)


def _write_private(path: Path, data: bytes):
    path.write_bytes(data)
    if os.name != "nt":
        os.chmod(path, 0o600)


def ensure_ca(tls_dir: Path):
    x509, hashes, serialization, ec, _, NameOID = _crypto()
    tls_dir.mkdir(parents=True, exist_ok=True)
    key_p, crt_p = tls_dir / "ca.key", tls_dir / "ca.crt"
    if key_p.exists() and crt_p.exists():
        return (serialization.load_pem_private_key(key_p.read_bytes(), None),
                x509.load_pem_x509_certificate(crt_p.read_bytes()))
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, f"Disnuts private CA ({socket.gethostname()})"),
                      x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Disnuts")])
    now = _now()
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - dt.timedelta(minutes=5)).not_valid_after(now + dt.timedelta(days=CA_DAYS))
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .add_extension(x509.KeyUsage(digital_signature=True, key_cert_sign=True, crl_sign=True,
                                         content_commitment=False, key_encipherment=False, data_encipherment=False,
                                         key_agreement=False, encipher_only=False, decipher_only=False), critical=True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
            .sign(key, hashes.SHA256()))
    _write_private(key_p, key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                            serialization.NoEncryption()))
    crt_p.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return key, cert


def _cert_names(cert) -> set[str]:
    x509 = _crypto()[0]
    try:
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    except x509.ExtensionNotFound:
        return set()
    return {str(v) for v in san.get_values_for_type(x509.DNSName)} | \
           {str(v) for v in san.get_values_for_type(x509.IPAddress)}


def ensure_server_cert(tls_dir: Path, extra_names=()) -> tuple[Path, Path, bool]:
    """Returns (cert path, key path, made_new)."""
    x509, hashes, serialization, ec, EKU, NameOID = _crypto()
    ca_key, ca_cert = ensure_ca(tls_dir)
    names = local_names() | {str(n).strip().lower() for n in extra_names if str(n).strip()}
    names = {str(ipaddress.ip_address(n)) if _is_ip(n) else n for n in names}
    crt_p, key_p = tls_dir / "server.crt", tls_dir / "server.key"
    if crt_p.exists() and key_p.exists():
        cur = x509.load_pem_x509_certificate(crt_p.read_bytes())
        fresh = cur.not_valid_after_utc - _now() > dt.timedelta(days=RENEW_DAYS)
        if fresh and names <= _cert_names(cur) and cur.issuer == ca_cert.subject:
            return crt_p, key_p, False
    key = ec.generate_private_key(ec.SECP256R1())
    now = _now()
    cert = (x509.CertificateBuilder()
            .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, f"Disnuts ({socket.gethostname()})")]))
            .issuer_name(ca_cert.subject).public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - dt.timedelta(minutes=5)).not_valid_after(now + dt.timedelta(days=CERT_DAYS))
            .add_extension(x509.SubjectAlternativeName(_san(names)), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.ExtendedKeyUsage([EKU.SERVER_AUTH]), critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
            .sign(ca_key, hashes.SHA256()))
    _write_private(key_p, key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                            serialization.NoEncryption()))
    # full chain, so clients that only know the CA can verify
    crt_p.write_bytes(cert.public_bytes(serialization.Encoding.PEM) + ca_cert.public_bytes(serialization.Encoding.PEM))
    return crt_p, key_p, True


def _is_ip(n: str) -> bool:
    try:
        ipaddress.ip_address(n)
        return True
    except ValueError:
        return False


def ssl_context(tls_dir: Path, extra_names=()) -> ssl.SSLContext:
    crt, key, _ = ensure_server_cert(tls_dir, extra_names)
    ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(str(crt), str(key))
    return ctx


def ca_fingerprint(tls_dir: Path) -> str | None:
    p = tls_dir / "ca.crt"
    if not p.exists():
        return None
    x509, hashes, *_ = _crypto()
    fp = x509.load_pem_x509_certificate(p.read_bytes()).fingerprint(hashes.SHA256()).hex().upper()
    return ":".join(fp[i:i + 2] for i in range(0, len(fp), 2))
