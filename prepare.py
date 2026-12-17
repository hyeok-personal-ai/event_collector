"""Authenticate the release bytes before unpacking them on the ephemeral runner."""
import base64
import hashlib
import io
import os
import tarfile

DIGEST = 'acecbfe8262062d6a54102ab5791d67bb3b5b43dcc87f722baf03af0a68dbd82'

def prepare():
    encoded = os.environ.pop('BUNDLE_1', '') + os.environ.pop('BUNDLE_2', '')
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
