# JWTVerifier accepts a token whose nbf is in the future

`JWTVerifier.load_access_token` returns an `AccessToken` for a validly signed token whose `nbf` (not before) claim is still in the future. `exp` is enforced, `nbf` is not. RFC 7519 section 4.1.5 says a token must not be accepted before its `nbf` time. I expected `None`, I get an `AccessToken`. A token with an expired `exp` is rejected as expected.

### Example Code

```python
import asyncio
import time

from joserfc import jwk, jwt

from fastmcp.server.auth.providers.jwt import JWTVerifier, RSAKeyPair

key_pair = RSAKeyPair.generate()
verifier = JWTVerifier(
    public_key=key_pair.public_key,
    issuer="https://issuer.example",
    audience="my-api",
)

now = int(time.time())
token = jwt.encode(
    {"alg": "RS256"},
    {
        "iss": "https://issuer.example",
        "aud": "my-api",
        "sub": "user",
        "exp": now + 7200,
        "nbf": now + 3600,  # valid only from one hour from now
    },
    jwk.import_key(key_pair.private_key.get_secret_value(), "RSA"),
    algorithms=["RS256"],
)


async def main():
    print(await verifier.load_access_token(token))  # expected None


asyncio.run(main())
```

### Version Information

```
FastMCP version: 4.2.0
MCP version: 2.3.0
Python version: 3.13.14
Platform: Windows-11-10.0.26300-SP0
```
