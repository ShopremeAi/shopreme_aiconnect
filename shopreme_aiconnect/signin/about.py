"""The two public documents that tell Claude how to sign a person in."""

from shopreme_aiconnect.http.address import AUTHORIZE, CONNECT, REVOKE, SCOPE, TOKEN, site
from shopreme_aiconnect.http.reply import as_json


def resource():
    return as_json({
        "resource": site() + CONNECT,
        "resource_name": "Shopreme AI Connect",
        "authorization_servers": [site()],
        "scopes_supported": [SCOPE],
        "bearer_methods_supported": ["header"],
    })


def sign_in():
    here = site()
    return as_json({
        "issuer": here,
        "authorization_endpoint": here + AUTHORIZE,
        "token_endpoint": here + TOKEN,
        "revocation_endpoint": here + REVOKE,
        "scopes_supported": [SCOPE],
        "response_types_supported": ["code"],
        "response_modes_supported": ["query"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "token_endpoint_auth_methods_supported": ["none"],
        "revocation_endpoint_auth_methods_supported": ["none"],
        "code_challenge_methods_supported": ["S256"],
        "client_id_metadata_document_supported": True,
        "authorization_response_iss_parameter_supported": True,
    })
