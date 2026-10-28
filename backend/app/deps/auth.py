"""Verifies the Supabase JWT sent by the React app and resolves the
caller's role from the profiles table (RLS is bypassed via service role,
so the role check happens here).

With AUTH_LOCAL_JWT=true the token signature is checked in-process (no
Supabase Auth round trip). Whenever local verification is impossible (no
signing key available), the remote Supabase check is used instead — an
unverified token is never accepted."""

import logging
import threading
import time
from functools import lru_cache

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from ..config import get_settings
from ..services.supabase_client import get_supabase

logger = logging.getLogger(__name__)

_bearer = HTTPBearer(auto_error=False)

_ASYMMETRIC_ALGORITHMS = ("RS256", "ES256", "EdDSA")
_PROFILE_CACHE_MAX = 10_000
_profile_lock = threading.Lock()
_profile_cache: dict[str, tuple[float, str, str | None]] = {}  # id -> (expires, role, name)


class _LocalVerificationUnavailable(Exception):
    """No key to verify this token locally; use the remote check."""


def _unauthorized() -> HTTPException:
    return HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired token")


@lru_cache
def _jwks_client() -> jwt.PyJWKClient:
    url = f"{get_settings().supabase_url.rstrip('/')}/auth/v1/.well-known/jwks.json"
    # Public keys are cached in-process; a rotated key id triggers a refetch.
    return jwt.PyJWKClient(url, cache_keys=True, lifespan=600, timeout=5)


def _verify_locally(token: str) -> dict:
    """Return verified claims. Raises jwt.InvalidTokenError for a bad/expired
    token, or _LocalVerificationUnavailable when no key can check it."""
    algorithm = jwt.get_unverified_header(token).get("alg")
    if algorithm == "HS256":
        secret = get_settings().supabase_jwt_secret
        if not secret:
            raise _LocalVerificationUnavailable("SUPABASE_JWT_SECRET is not set")
        key = secret
    elif algorithm in _ASYMMETRIC_ALGORITHMS:
        try:
            key = _jwks_client().get_signing_key_from_jwt(token).key
        except jwt.PyJWKClientError as exc:
            # JWKS unreachable or unknown key id: let Supabase decide.
            raise _LocalVerificationUnavailable(str(exc)) from exc
    else:
        raise jwt.InvalidTokenError(f"Unsupported token algorithm: {algorithm}")
    return jwt.decode(
        token,
        key,
        algorithms=[algorithm],
        audience="authenticated",
        options={"require": ["exp", "sub"]},
        leeway=30,  # tolerate small clock differences between servers
    )


def _identity_from_claims(claims: dict) -> dict:
    return {
        "id": claims["sub"],
        "email": claims.get("email"),
        "metadata_name": (claims.get("user_metadata") or {}).get("full_name"),
    }


def _identity_from_supabase(token: str) -> dict:
    try:
        user = get_supabase().auth.get_user(token).user
    except Exception:
        raise _unauthorized()
    if user is None:
        raise _unauthorized()
    return {
        "id": user.id,
        "email": user.email,
        "metadata_name": (user.user_metadata or {}).get("full_name"),
    }


def _load_profile(user_id: str) -> tuple[str, str | None]:
    """(role, full_name), reused for AUTH_PROFILE_CACHE_SECONDS."""
    ttl = get_settings().auth_profile_cache_seconds
    now = time.monotonic()
    if ttl > 0:
        with _profile_lock:
            cached = _profile_cache.get(user_id)
            if cached and cached[0] > now:
                return cached[1], cached[2]
    try:
        profile = (
            get_supabase()
            .table("profiles")
            .select("role, full_name")
            .eq("id", user_id)
            .maybe_single()
            .execute()
        )
    except Exception:
        # A transient PostgREST/network blip must not turn every authenticated
        # request into a raw 500 — tell the client to retry instead.
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Authentication service temporarily unavailable — please try again.",
        )
    role = profile.data["role"] if profile and profile.data else "student"
    name = (profile.data or {}).get("full_name") if profile else None
    if ttl > 0:
        with _profile_lock:
            if len(_profile_cache) >= _PROFILE_CACHE_MAX:
                _profile_cache.clear()
            _profile_cache[user_id] = (now + ttl, role, name)
    return role, name


def get_current_user(
    creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> dict:
    if creds is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Missing bearer token")

    identity = None
    if get_settings().auth_local_jwt:
        try:
            identity = _identity_from_claims(_verify_locally(creds.credentials))
        except jwt.InvalidTokenError:
            raise _unauthorized()
        except _LocalVerificationUnavailable as exc:
            logger.warning("Local JWT verification unavailable (%s); using Supabase Auth", exc)
    if identity is None:
        identity = _identity_from_supabase(creds.credentials)

    role, name = _load_profile(identity["id"])
    return {
        "id": identity["id"],
        "email": identity["email"],
        "name": name or identity["metadata_name"],
        "role": role,
    }


def require_admin(user: dict = Depends(get_current_user)) -> dict:
    if user["role"] not in ("admin", "superadmin"):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Admin access required")
    return user


def require_superadmin(user: dict = Depends(get_current_user)) -> dict:
    if user["role"] != "superadmin":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Superadmin access required")
    return user
