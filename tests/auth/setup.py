from base64 import b64encode
from pathlib import Path
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import (
    Encoding, NoEncryption, PrivateFormat, PublicFormat,
)

# Disposable signing material matching Account's AdminLoginIntegrationTest.
pair = rsa.generate_private_key(public_exponent=65537, key_size=2048)
private = pair.private_bytes(Encoding.DER, PrivateFormat.PKCS8, NoEncryption())
public = pair.public_key().public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
Path("/keys/signing.properties").write_text(
    f"moduta.account.signing.private-key={b64encode(private).decode()}\n"
    "moduta.account.signing.keys[0].key-id=fixture\n"
    f"moduta.account.signing.keys[0].public-key={b64encode(public).decode()}\n"
    "moduta.account.signing.keys[0].use=CURRENT\n"
    "moduta.account.signing.keys[0].valid-from=2020-01-01T00:00:00Z\n"
)
