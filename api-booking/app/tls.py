"""Contexto TLS compartido por los clientes HTTP (GANZ, Blue Pacific, DB Gateway).

Usa el almacén de certificados del sistema operativo (en Windows, el mismo que el
navegador) mediante `truststore`, en lugar del paquete certifi de Python. Así se
validan cadenas a las que les falta el certificado intermedio o firmadas por una CA
corporativa instalada en el servidor. La verificación del certificado y del nombre
de host sigue siempre activa.
"""
import ssl
from functools import lru_cache

import truststore


@lru_cache(maxsize=1)
def ssl_context() -> ssl.SSLContext:
    ctx = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    return ctx
