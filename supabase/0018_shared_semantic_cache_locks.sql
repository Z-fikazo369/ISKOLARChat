-- Coordinate identical in-flight questions across backend instances.
CREATE TABLE IF NOT EXISTS semantic_cache_locks (
  cache_key TEXT PRIMARY KEY
    CHECK (cache_key ~ '^[a-f0-9]{64}$'),
  owner_token UUID NOT NULL,
  lease_expires_at TIMESTAMPTZ NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);

ALTER TABLE semantic_cache_locks ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE semantic_cache_locks FROM PUBLIC, anon, authenticated;
GRANT ALL ON TABLE semantic_cache_locks TO service_role;

CREATE OR REPLACE FUNCTION claim_semantic_cache_lock(
  p_cache_key TEXT,
  p_owner_token UUID,
  p_lease_seconds INTEGER DEFAULT 300
)
RETURNS BOOLEAN
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
  v_claimed BOOLEAN := FALSE;
BEGIN
  IF p_cache_key IS NULL
     OR p_cache_key !~ '^[a-f0-9]{64}$'
     OR p_owner_token IS NULL
     OR p_lease_seconds < 30
     OR p_lease_seconds > 900 THEN
    RAISE EXCEPTION 'Invalid semantic cache lock parameters'
      USING ERRCODE = '22023';
  END IF;

  INSERT INTO semantic_cache_locks (cache_key, owner_token, lease_expires_at)
  VALUES (
    p_cache_key,
    p_owner_token,
    clock_timestamp() + make_interval(secs => p_lease_seconds)
  )
  ON CONFLICT (cache_key) DO UPDATE
    SET owner_token = EXCLUDED.owner_token,
        lease_expires_at = EXCLUDED.lease_expires_at,
        created_at = clock_timestamp()
    WHERE semantic_cache_locks.lease_expires_at <= clock_timestamp()
  RETURNING TRUE INTO v_claimed;

  DELETE FROM semantic_cache_locks
   WHERE lease_expires_at <= clock_timestamp();

  RETURN COALESCE(v_claimed, FALSE);
END;
$$;

CREATE OR REPLACE FUNCTION release_semantic_cache_lock(
  p_cache_key TEXT,
  p_owner_token UUID
)
RETURNS VOID
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
BEGIN
  DELETE FROM semantic_cache_locks
   WHERE cache_key = p_cache_key
     AND owner_token = p_owner_token;
END;
$$;

REVOKE ALL ON FUNCTION claim_semantic_cache_lock(TEXT, UUID, INTEGER)
  FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION claim_semantic_cache_lock(TEXT, UUID, INTEGER)
  TO service_role;

REVOKE ALL ON FUNCTION release_semantic_cache_lock(TEXT, UUID)
  FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION release_semantic_cache_lock(TEXT, UUID)
  TO service_role;
