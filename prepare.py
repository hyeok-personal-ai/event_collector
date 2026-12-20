"""Authenticate the release bytes before unpacking them on the ephemeral runner."""
import base64
import hashlib
import io
import os
import tarfile

DIGEST = '3734f80c5c246998ea950971424c8b7b1199d6480e3ebd19ba959d525ece1798'

def prepare():
    encoded = ''.join(os.environ.pop(f'BUNDLE_{i}', '') for i in range(1, 4))
    blob = base64.b64decode(encoded, validate=True)
    if hashlib.sha256(blob).hexdigest() != DIGEST:
        raise SystemExit('Missing or mismatched release')
    with tarfile.open(fileobj=io.BytesIO(blob), mode='r:xz') as archive:
        for item in archive:
            if not (item.isdir() or item.isfile()) or item.name.split('/')[0] not in ('app','tests'):
                raise SystemExit('Unexpected release member')
            archive.extract(item, filter='data')

if __name__ == '__main__':
    prepare()
