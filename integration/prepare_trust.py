#!/usr/bin/env python3
"""Extract the unmodified fixed CA bundle after verifying its published wheel hash.

Standard library only. No package import, network request or global trust change.
The independent bootstrap anchors are recorded by Python.org and PyPI.
"""
import hashlib
from pathlib import Path
import ssl
import zipfile

ROOT = Path(__file__).resolve().parents[1]
CERTIFI_SHA256 = '42d35340cc5b9ba78e818ddbff0c5b1c2b779de448a340fd1b989f5fa8670e1b'
PIP_SHA256 = 'fd7f4dfa8190e014013b9f08f3e973f4e4c26ffd179a204895533a7254813a70'


def checked_bytes(path, digest):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f'published SHA-256 mismatch: {path.name}')
    return data


def prepare():
    wheel = ROOT / 'artifacts/wheelhouse/certifi-2026.10.19-py3-none-any.whl'
    checked_bytes(wheel, CERTIFI_SHA256)
    with zipfile.ZipFile(wheel) as archive:
        pem = archive.read('certifi/cacert.pem')
        license_name = next(n for n in archive.namelist() if n.endswith('/LICENSE'))
        license_data = archive.read(license_name)
    context = ssl.create_default_context(cadata=pem.decode('ascii'))
    names = {value for cert in context.get_ca_certs() for rdn in cert['subject']
             for key, value in rdn if key == 'commonName'}
    prohibited = {'AAA Certificate Services', 'emSign ECC Root CA - G3'}
    if names & prohibited:
        raise ValueError(f'distrusted roots remain: {sorted(names & prohibited)}')
    destination = ROOT / 'config/trust'
    destination.mkdir(exist_ok=True)
    empty = destination / 'empty'
    if empty.is_symlink():
        raise ValueError('CA exclusion directory must not be a symlink')
    empty.mkdir(exist_ok=True)
    if any(empty.iterdir()):
        raise ValueError('CA exclusion directory must be empty')
    (destination / 'cacert.pem').write_bytes(pem)
    (destination / 'CERTIFI-LICENSE').write_bytes(license_data)
    return destination / 'cacert.pem'


if __name__ == '__main__':
    bundle = prepare()
    print(f'Fixed project CA bundle: {bundle}')
