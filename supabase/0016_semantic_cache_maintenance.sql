-- Shared semantic-cache counters for admin maintenance and cross-instance
-- reporting. These count cache events, not exact Gemini tokens.
CREATE TABLE IF NOT EXISTS semantic_cache_metrics (
  id SMALLINT PRIMARY KEY CHECK (id = 1),
  hits BIGINT NOT NULL DEFAULT 0 CHECK (hits >= 0),
  misses BIGINT NOT NULL DEFAULT 0 CHECK (misses >= 0),
  stores BIGINT NOT NULL DEFAULT 0 CHECK (stores >= 0),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);

INSERT INTO semantic_cache_metrics (id)
VALUES (1)
ON CONFLICT (id) DO NOTHING;

ALTER TABLE semantic_cache_metrics ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE semantic_cache_metrics FROM anon, authenticated;
GRANT SELECT ON TABLE semantic_cache_metrics TO service_role;

CREATE OR REPLACE FUNCTION record_semantic_cache_event(p_event TEXT)
RETURNS VOID
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
BEGIN
  IF p_event IS NULL OR p_event NOT IN ('hit', 'miss', 'store') THEN
    RAISE EXCEPTION 'Invalid semantic cache event';
  END IF;

  INSERT INTO semantic_cache_metrics (id)
  VALUES (1)
  ON CONFLICT (id) DO NOTHING;

  UPDATE semantic_cache_metrics
     SET hits = hits + CASE WHEN p_event = 'hit' THEN 1 ELSE 0 END,
         misses = misses + CASE WHEN p_event = 'miss' THEN 1 ELSE 0 END,
         stores = stores + CASE WHEN p_event = 'store' THEN 1 ELSE 0 END,
         updated_at = clock_timestamp()
   WHERE id = 1;
END;
$$;

REVOKE ALL ON FUNCTION record_semantic_cache_event(TEXT)
  FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION record_semantic_cache_event(TEXT)
  TO service_role;

CREATE OR REPLACE FUNCTION reset_semantic_cache_metrics()
RETURNS VOID
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
BEGIN
  UPDATE semantic_cache_metrics
     SET hits = 0,
         misses = 0,
         stores = 0,
         updated_at = clock_timestamp()
   WHERE id = 1;
END;
$$;

REVOKE ALL ON FUNCTION reset_semantic_cache_metrics()
  FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION reset_semantic_cache_metrics()
  TO service_role;
