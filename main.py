import os
from fastapi import FastAPI, Depends, HTTPException, status
from fastapi_azure_auth.auth import SingleTenantAzureAuthorizationCodeBearer

# ── Configuration ──────────────────────────────────────────────
TENANT_ID = os.getenv("TENANT_ID", "your-tenant-id")
CLIENT_ID = os.getenv("CLIENT_ID", "your-client-id")

# ── Auth Scheme ────────────────────────────────────────────────
# This dependency validates the JWT bearer token sent in the
# Authorization header against Microsoft Entra ID's public keys.
azure_scheme = SingleTenantAzureAuthorizationCodeBearer(
    app_client_id=CLIENT_ID,
    tenant_id=TENANT_ID,
    scopes={
        f"api://{CLIENT_ID}/user_impersonation": "user_impersonation",
    },
)

# ── App ────────────────────────────────────────────────────────
app = FastAPI(
    title="FastAPI + Entra ID",
    swagger_ui_oauth2_redirect_url="/oauth2-redirect",
    swagger_ui_init_oauth={
        "usePkceWithAuthorizationCodeGrant": True,
        "clientId": CLIENT_ID,
    },
)

@app.on_event("startup")
async def load_config() -> None:
    """Fetch OpenID metadata and JWKS from Entra ID on startup."""
    await azure_scheme.openid_config.load_config()

# ── Endpoints ──────────────────────────────────────────────────

@app.get("/public")
async def public():
    """No authentication required."""
    return {"message": "This is a public endpoint."}

@app.get("/protected")
async def protected(user: dict = Depends(azure_scheme)):
    """
    Protected endpoint — requires a valid JWT from Entra ID.
    The `user` dict contains the JWT claims (sub, aud, iss, roles, etc.).
    """
    return {
        "message": "You are authenticated!",
        "user": user,
    }

@app.get("/admin")
async def admin(user: dict = Depends(azure_scheme)):
    """
    Role-based endpoint — requires the 'admin' role in the JWT.
    """
    roles = user.get("roles", [])
    if "admin" not in roles:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin role required.",
        )
    return {"message": "Admin access granted.", "user": user}

