# from functools import lru_cache

# from supabase import Client, create_client

# from ..config import get_settings


# @lru_cache
# def get_supabase() -> Client:
#     """Service-role client — bypasses RLS. Backend use only, never expose."""
#     s = get_settings()
#     return create_client(s.supabase_url, s.supabase_service_role_key)

from functools import lru_cache

import httpx
from supabase import Client, ClientOptions, create_client

from ..config import get_settings


@lru_cache
def get_supabase() -> Client:
    """Service-role client — bypasses RLS. Backend use only, never expose."""
    s = get_settings()
    http_client = httpx.Client(
        http2=False,
        transport=httpx.HTTPTransport(retries=3),
        timeout=httpx.Timeout(15.0, connect=5.0),
    )
    return create_client(
        s.supabase_url,
        s.supabase_service_role_key,
        options=ClientOptions(httpx_client=http_client),
    )
