# FastAPI + Microsoft Entra ID Authentication
A complete FastAPI backend that authenticates users against Microsoft Entra ID (formerly Azure AD) using JWT bearer tokens.

#Prerequisites
Before running the code, you need to configure an App Registration in the Azure Portal:

1. Create an App Registration in your Entra ID tenant
2. Expose an API scope — e.g., user_impersonation (or use the default) (app Registration -> Manage -> Application ID URI - Add)
3. Create a client secret — save the value; you won't see it again 
4. Note these values: TENANT_ID, CLIENT_ID, CLIENT_SECRET

For multi-tenant apps, set SIGN_UP_SIGN_IN_AUDIENCE to AzureADMyOrg (single tenant) or AzureADandPersonalMicrosoftAccount (multi-tenant) in the app manifest.



# Option A: Production-Ready (using fastapi-azure-auth)


Get Token:

## How to run main.py:
```bash
export $(grep -v '^#' .env | xargs) && uv run uvicorn main:app --host 0.0.0.0 --port 8000
```

## How to test /public (no auth):
```bash
curl -s http://localhost:8000/public | jq
```

## How to test /protected (requires JWT):
```bash
export $(grep -v '^#' .env | xargs)
TOKEN=$(curl -s -X POST \
  "https://login.microsoftonline.com/${TENANT_ID}/oauth2/v2.0/token" \
  -H "Content-Type: application/x-www-form-urlencoded" \
  -d "client_id=${CLIENT_ID}" \
  -d "client_secret=${CLIENT_SECRET}" \
  -d "scope=api://${CLIENT_ID}/.default" \
  -d "grant_type=client_credentials" | jq -r '.access_token')

curl -s -H "Authorization: Bearer ${TOKEN}" http://localhost:8000/protected | jq
```

## Fix for "Token contains invalid claims" error:

Your Azure App Registration is issuing **v1.0 tokens** but `fastapi-azure-auth` only supports **v2.0 tokens**. To fix this:

1. Go to **Microsoft Entra admin center** → **App registrations** → your app
2. Go to **Manifest** (left sidebar)
3. Find `"accessTokenAcceptedVersion"` and change it to `2`:
   ```json
   "accessTokenAcceptedVersion": 2
   ```
4. Click **Save**
5. Wait 5-10 minutes for the change to propagate
6. Get a fresh token and test again — the token should now show `"ver": "2.0"`


## How to check token version from command line:
```bash
export $(grep -v '^#' .env | xargs)
TOKEN=$(curl -s -X POST \
  "https://login.microsoftonline.com/${TENANT_ID}/oauth2/v2.0/token" \
  -H "Content-Type: application/x-www-form-urlencoded" \
  -d "client_id=${CLIENT_ID}" \
  -d "client_secret=${CLIENT_SECRET}" \
  -d "scope=api://${CLIENT_ID}/.default" \
  -d "grant_type=client_credentials" | jq -r '.access_token')

echo "$TOKEN" | cut -d'.' -f2 | python3 -c "
import sys, base64, json
data=sys.stdin.read().strip()
padded=data+'='*(4-len(data)%4)
claims=json.loads(base64.urlsafe_b64decode(padded))
print(f'ver: {claims.get(\"ver\", \"unknown\")}')
print(f'iss: {claims.get(\"iss\", \"unknown\")}')
print(f'aud: {claims.get(\"aud\", \"unknown\")}')
"
```

## Your current token shows:
- **ver: 1.0** (v1.0 token — incompatible with fastapi-azure-auth)
- **iss: https://sts.windows.net/...** (v1.0 issuer format)
- **aud: api://2e4cfc56-...** (audience is the API URI)

## To get a v2.0 token, you MUST change the Azure App Registration:

Run this Azure CLI command to update the manifest (no portal needed):
```bash
az rest --method PATCH \
  --uri "https://graph.microsoft.com/v1.0/applications/<object-id>" \
  --headers 'Content-Type=application/json' \
  --body '{"api":{"requestedAccessTokenVersion":2}}'
```

To find the `<object-id>` (not the client ID), run:
```bash
az ad app list --query "[?appId=='${CLIENT_ID}'].id" -o tsv
```

After setting `requestedAccessTokenVersion` to `2`, wait 5-10 minutes, then re-run the token command above. The token should then show `"ver": "2.0"` and the `/protected` endpoint will work.




# Option B: Manual JWT Validation (educational)

> **What you'll learn:**
> - How Microsoft Entra ID creates and signs JWT access tokens
> - How FastAPI validates those tokens using public-key cryptography
> - How to test authentication with `curl` commands
>
> All code for this section is in the **`OptionB/`** folder.

---

## Prerequisites

Install the required packages:

```bash
pip install "fastapi>=0.110" "uvicorn[standard]" "httpx>=0.27" "PyJWT>=2.8" "cryptography>=42" python-multipart
```

---

## Part 1: How Entra ID Creates a JWT

When a client authenticates, Microsoft Entra ID issues a **JWT (JSON Web Token)**. Here's the step-by-step flow:

### Step 1: The client sends credentials

Your application sends a request to Microsoft's authorization server:

```
POST https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token
```

Depending on your use case, this happens through one of four OAuth 2.0 flows:

| Flow | When to use |
|---|---|
| **Authorization Code** | Interactive user login (browser redirect) |
| **Client Credentials** | App-only, no user involved (server-to-server) |
| **Device Code** | CLI or headless devices (no browser) |
| **Refresh Token** | Get a new access token when the old one expires |

### Step 2: Entra ID validates the credentials

Microsoft checks the `client_id`, `client_secret` (or certificate), and the requested `scope`. If everything is valid, it proceeds to issue a token.

### Step 3: Entra ID signs and returns the JWT

The token is signed using Entra ID's **private RSA key** with the **RS256** algorithm. A JWT has three parts:

| Part | Content | Example |
|---|---|---|
| **Header** | Algorithm and key ID | `{"alg": "RS256", "kid": "key-id", "typ": "JWT"}` |
| **Payload** | Claims (user/app data) | `sub`, `aud`, `iss`, `exp`, `roles`, `scp`, `preferred_username` |
| **Signature** | RSA signature | Computed with Entra ID's private key |

> **Important:** The JWT is **signed, not encrypted**. Anyone can read its contents, but only Entra ID can create a valid signature. Your API verifies the signature using Entra ID's **public keys**, published at the JWKS endpoint.

### Step 4: The client receives the token

The response contains the JWT in the `access_token` field:

```json
{
  "token_type": "Bearer",
  "expires_in": 3599,
  "access_token": "eyJ0eXAiOiJKV1QiLCJhbGciOiJSUzI1NiIs..."
}
```

The client then sends this token to your FastAPI backend in the `Authorization` header:

```
Authorization: Bearer <token>
```

---

## Part 2: How FastAPI Validates the JWT

FastAPI uses **dependency injection** to enforce authentication before any endpoint handler runs. Here's what happens on each request:

### Step 1: Extract the token from the request

FastAPI reads the `Authorization: Bearer <token>` header. If the header is missing or malformed, it returns **401 Unauthorized**.

> See `OptionB/auth.py`, line 23: `credentials: HTTPAuthorizationCredentials = Depends(HTTPBearer())`

### Step 2: Fetch Entra ID's public keys (JWKS)

FastAPI downloads the public keys from:

```
https://login.microsoftonline.com/{tenant}/discovery/v2.0/keys
```

> See `OptionB/auth.py`, lines 14–20: the `get_jwks()` function caches these keys in memory.

### Step 3: Find the correct public key

Each JWT header contains a `kid` (key ID). FastAPI matches this `kid` to the correct public key from the JWKS response.

> See `OptionB/auth.py`, lines 36–47: the loop that finds the matching key.

### Step 4: Verify the signature

Using the matched public key, FastAPI verifies the JWT signature (RS256 algorithm). If the signature doesn't match, the token is rejected.

> See `OptionB/auth.py`, lines 56–62: `jwt.decode()` with `algorithms=["RS256"]`.

### Step 5: Validate the claims

FastAPI checks three critical claims:

| Claim | What it checks | Why it matters |
|---|---|---|
| **`aud` (audience)** | Matches your API's `client_id` | Ensures the token was meant for *your* API |
| **`iss` (issuer)** | Matches `https://login.microsoftonline.com/{tenant}/v2.0` | Ensures the token came from Entra ID |
| **`exp` (expiration)** | Token hasn't expired yet | Prevents replay attacks with old tokens |

> See `OptionB/auth.py`, lines 60–61: `audience=CLIENT_ID` and `issuer=...`

### Step 6: Return the claims or raise an error

- **If validation fails** → `HTTPException(401)` is raised. The endpoint handler is **never called**.
- **If validation succeeds** → The decoded claims `dict` is returned. The endpoint handler can use `user["roles"]` or `user["preferred_username"]` for authorization logic.

---

## Visual Summary

```
Client ──(Authorization: Bearer <jwt>)──> FastAPI
                                              │
                                              ▼
                               [Dependency: verify_token]
                                              │
                            ┌─────────────────┴─────────────────┐
                            │                                   │
                     Invalid/Missing                     Valid token
                            │                                   │
                            ▼                                   ▼
               HTTPException(401)           Claims dict passed to handler
                                              │
                                              ▼
                               [Handler checks roles/scopes]
                                              │
                            ┌─────────────────┴─────────────────┐
                            │                                   │
                      Missing role                    Authorized
                            │                                   │
                            ▼                                   ▼
               HTTPException(403)                     200 OK + response
```

---

## Testing with curl

### Step 1: Get a JWT from Entra ID

Use the **Client Credentials** flow (app-only, no browser needed). Replace the placeholder values with your own:

```bash
# Set your credentials
TENANT_ID="your-tenant-id"
CLIENT_ID="your-client-id"
CLIENT_SECRET="your-client-secret"

# Request a token
curl -X POST \
  "https://login.microsoftonline.com/${TENANT_ID}/oauth2/v2.0/token" \
  -H "Content-Type: application/x-www-form-urlencoded" \
  -d "client_id=${CLIENT_ID}" \
  -d "client_secret=${CLIENT_SECRET}" \
  -d "scope=api://${CLIENT_ID}/.default" \
  -d "grant_type=client_credentials"
```

**Response:**

```json
{
  "token_type": "Bearer",
  "expires_in": 3599,
  "ext_expires_in": 3599,
  "access_token": "eyJ0eXAiOiJKV1QiLCJhbGciOiJSUzI1NiIs..."
}
```

### Step 2: Call the protected endpoint

```bash
# Save the token from Step 1
ACCESS_TOKEN="eyJ0eXAiOiJKV1QiLCJhbGciOiJSUzI1NiIs..."

# Call the protected endpoint
curl -H "Authorization: Bearer ${ACCESS_TOKEN}" \
  http://localhost:8000/protected
```

**Response:**

```json
{
  "message": "You are authenticated!",
  "user": {
    "aud": "your-client-id",
    "iss": "https://login.microsoftonline.com/tenant-id/v2.0",
    "iat": 1700000000,
    "exp": 1700003600,
    "name": "Your App Name",
    "oid": "app-object-id",
    "tid": "tenant-id",
    "scp": "user_impersonation",
    "roles": []
  }
}
```

### One-liner: Get token + call endpoint

```bash
TOKEN=$(curl -s -X POST \
  "https://login.microsoftonline.com/${TENANT_ID}/oauth2/v2.0/token" \
  -H "Content-Type: application/x-www-form-urlencoded" \
  -d "client_id=${CLIENT_ID}" \
  -d "client_secret=${CLIENT_SECRET}" \
  -d "scope=api://${CLIENT_ID}/.default" \
  -d "grant_type=client_credentials" | jq -r '.access_token')

curl -H "Authorization: Bearer ${TOKEN}" http://localhost:8000/protected
```

---

## Running the Application

```bash
# 1. Install dependencies
pip install -r requirements.txt

# 2. Set environment variables
export TENANT_ID="your-tenant-id"
export CLIENT_ID="your-client-id"
export CLIENT_SECRET="your-client-secret"

# 3. Start the server
uvicorn main:app --reload --port 8000

# 4. Open docs at http://localhost:8000/docs
#    Click "Authorize" to log in via Entra ID (OAuth2 popup)
```

### Swagger UI Integration

With `swagger_ui_oauth2_redirect_url` and `swagger_ui_init_oauth` configured, the OpenAPI docs at `/docs` show an **Authorize** button. Clicking it opens Microsoft's login page, and the returned token is automatically used for all subsequent requests in the UI.

---

## Key Takeaways

| Concept | How it works |
|---|---|
| **JWT generation** | Entra ID signs a JWT with its private RSA key after validating client credentials |
| **JWT validation** | FastAPI fetches Entra ID's public keys (JWKS) and verifies the signature, audience, issuer, and expiration |
| **Access restriction** | FastAPI's dependency injection runs the auth check *before* the handler. Returns 401 if no/invalid token, 403 if insufficient roles |
| **Token caching** | JWKS keys are cached in memory and refreshed on startup. The JWT itself is stateless (no server-side session) |
| **Scopes vs Roles** | Scopes (`scp`) are configured in the app registration. Roles (`roles`) come from app roles assigned to a user or group |



Q: Is it possible to deploy the suggested solution behind a firewall in a private and nated network?

A: 
Great question — yes, this works perfectly behind a firewall in a private/NATed network. Let me break down the key points:

## Yes, it works — here's why

**The FastAPI app only needs *outbound* HTTPS (port 443) to Microsoft Entra ID.** There's no inbound connectivity required from Entra ID back to your API. This is fundamentally different from some auth providers that use webhooks or callbacks.

### Network flow

```
[Your API behind firewall] ──HTTPS (outbound)──> [login.microsoftonline.com]
                                      ▲                    │
                                      │                    ▼
                                      │         [Fetches JWKS public keys]
                                      │
[Your clients] ──HTTPS (your network)──┘
```

### What the firewall needs to allow

| Direction | Protocol | Destination | Purpose |
|---|---|---|---|
| Outbound | TCP 443 | `*.login.microsoftonline.com` | Fetch JWKS (public keys) at startup |
| Outbound | TCP 443 | `*.microsoftonline.com` | OpenID discovery metadata |
| Inbound | TCP 80/443 | Your API (via reverse proxy/VPN) | Clients calling your API |

### Key points for private/NATed deployments

1. **NAT is transparent** — The API initiates outbound HTTPS connections, which work fine through NAT. No port forwarding or special NAT rules needed.

2. **No public IP required** — Your API can live entirely on a private network (10.x.x.x, 192.168.x.x, etc.). Clients reach it via VPN, private peering, or a reverse proxy.

3. **JWKS caching** — The `fastapi-azure-auth` library caches Entra ID's public keys in memory after the initial fetch at startup. This means the outbound call to Microsoft happens once (or when keys rotate), not on every request.

4. **Reverse proxy friendly** — You can place nginx, Apache, Azure Application Gateway, or any reverse proxy in front of FastAPI for TLS termination, rate limiting, and additional security layers.

5. **Azure Private Link** (optional) — For high-security environments, you can use Azure Private Link to access Entra ID endpoints over a private connection instead of the public internet.

### Common deployment patterns

- **On-premises**: API on a VM behind a corporate firewall → outbound HTTPS allowed to Microsoft endpoints
- **Azure VNet**: API in a private subnet → outbound via NAT gateway or default route to internet
- **Kubernetes**: API in a cluster with restricted egress → add firewall rules for `*.login.microsoftonline.com`
- **Docker**: Container on a private host → host's outbound HTTPS reaches Microsoft

### What *doesn't* work without changes

- **Blocking all outbound traffic** — If your firewall blocks *all* outbound HTTPS, you'll need to explicitly allow `*.login.microsoftonline.com`
- **Air-gapped networks** — If you have zero internet access, you'd need to manually cache and periodically update the JWKS keys (not recommended for production)

Microsoft publishes their full endpoint list at [Microsoft 365 URLs and IP ranges](https://learn.microsoft.com/en-us/microsoft-365/enterprise/microsoft-365-ip-web-endpoint-list). For Entra ID specifically, the key endpoints are `login.microsoftonline.com` and `login.windows.net`.