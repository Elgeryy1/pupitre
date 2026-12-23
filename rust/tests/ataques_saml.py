"""Los ataques a la respuesta SAML, aparte para que no tarde tanto."""
import asyncio

from entrar_saml import probar

if __name__ == "__main__":
    asyncio.run(probar("ataques"))
