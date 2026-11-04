-- ============================================================
-- Restore the admin-application trigger
--
-- Admin applications are created by a trigger on auth.users from the
-- metadata AdminApply.jsx sends at sign-up (migration 0004). Migration 0011
-- only replaced the trigger *function*; if 0004 was never applied, the
-- function exists but nothing calls it, so new applicants get an account
-- (role 'student') but no admin_applications row, and the superadmin
-- dashboard never shows them.
--
-- This migration (re)creates the function and the trigger, then recovers
-- applicants from the last 30 days who are still students and have no row.
-- Safe to re-run. Note: the superadmin "Delete" action removes only the
-- application row, so re-running within 30 days of a delete brings that
-- application back as pending.
--
-- Roll back: DROP TRIGGER IF EXISTS on_admin_application_user_created
--            ON auth.users;
-- ============================================================

CREATE OR REPLACE FUNCTION public.handle_new_admin_application()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $$
DECLARE
  application JSONB := NEW.raw_user_meta_data -> 'admin_application';
BEGIN
  IF application IS NULL
     OR jsonb_typeof(application) <> 'object'
     OR BTRIM(COALESCE(application ->> 'full_name', '')) = ''
     OR BTRIM(COALESCE(application ->> 'employee_id', '')) = ''
     OR BTRIM(COALESCE(application ->> 'department', '')) = ''
     OR BTRIM(COALESCE(application ->> 'position', '')) = ''
     OR BTRIM(COALESCE(application ->> 'phone', '')) = ''
     OR BTRIM(COALESCE(application ->> 'reason', '')) = '' THEN
    RETURN NEW;
  END IF;

  INSERT INTO public.admin_applications (
    user_id, full_name, employee_id, department, position,
    email, phone, reason, status
  )
  SELECT
    NEW.id,
    LEFT(BTRIM(application ->> 'full_name'), 200),
    LEFT(BTRIM(application ->> 'employee_id'), 100),
    LEFT(BTRIM(application ->> 'department'), 200),
    LEFT(BTRIM(application ->> 'position'), 200),
    NEW.email,
    LEFT(BTRIM(application ->> 'phone'), 50),
    LEFT(BTRIM(application ->> 'reason'), 4000),
    'pending'
  WHERE NOT EXISTS (
    SELECT 1
    FROM public.admin_applications AS existing
    WHERE existing.user_id = NEW.id
  );

  RETURN NEW;
END;
$$;

REVOKE ALL ON FUNCTION public.handle_new_admin_application()
  FROM PUBLIC, anon, authenticated;

DROP TRIGGER IF EXISTS on_admin_application_user_created ON auth.users;
CREATE TRIGGER on_admin_application_user_created
AFTER INSERT ON auth.users
FOR EACH ROW EXECUTE FUNCTION public.handle_new_admin_application();

-- Recover recent applicants who signed up while the trigger was missing.
INSERT INTO public.admin_applications (
  user_id, full_name, employee_id, department, position,
  email, phone, reason, status, created_at
)
SELECT
  users.id,
  LEFT(BTRIM(app ->> 'full_name'), 200),
  LEFT(BTRIM(app ->> 'employee_id'), 100),
  LEFT(BTRIM(app ->> 'department'), 200),
  LEFT(BTRIM(app ->> 'position'), 200),
  users.email,
  LEFT(BTRIM(app ->> 'phone'), 50),
  LEFT(BTRIM(app ->> 'reason'), 4000),
  'pending',
  users.created_at
FROM auth.users AS users
CROSS JOIN LATERAL (
  SELECT users.raw_user_meta_data -> 'admin_application' AS app
) AS meta
JOIN public.profiles AS profile
  ON profile.id = users.id AND profile.role = 'student'
WHERE users.created_at >= now() - INTERVAL '30 days'
  AND jsonb_typeof(app) = 'object'
  AND BTRIM(COALESCE(app ->> 'full_name', '')) <> ''
  AND BTRIM(COALESCE(app ->> 'employee_id', '')) <> ''
  AND BTRIM(COALESCE(app ->> 'department', '')) <> ''
  AND BTRIM(COALESCE(app ->> 'position', '')) <> ''
  AND BTRIM(COALESCE(app ->> 'phone', '')) <> ''
  AND BTRIM(COALESCE(app ->> 'reason', '')) <> ''
  AND NOT EXISTS (
    SELECT 1
    FROM public.admin_applications AS existing
    WHERE existing.user_id = users.id
  );

-- Shown in the SQL Editor: the trigger should be listed, and the recovered
-- applicants should appear as pending.
SELECT
  (SELECT count(*) FROM pg_trigger
    WHERE tgname = 'on_admin_application_user_created'
      AND tgrelid = 'auth.users'::regclass
      AND tgenabled <> 'D') AS admin_application_trigger_enabled,
  (SELECT count(*) FROM public.admin_applications
    WHERE status = 'pending') AS pending_applications;
