-- ============================================================
-- Open student sign-up to any email domain
--
-- Not every student has a .edu / .edu.ph address, so the sign-up domain
-- restriction from migration 0012 is removed. Usage is bounded per
-- account by the backend instead (CHAT_LIMIT_PER_DAY, FILE_LIMIT_PER_DAY,
-- ESCALATE_LIMIT_PER_DAY in backend/.env), so extra accounts made by one
-- person cannot run up provider costs or flood the admin queue.
--
-- Roles are unaffected: every new account is still a 'student'
-- (handle_new_user); admin access still requires superadmin approval.
--
-- Roll back: re-run 0012_edu_email_enforcement.sql.
-- ============================================================

DROP TRIGGER IF EXISTS on_auth_user_email_check ON auth.users;
DROP FUNCTION IF EXISTS public.enforce_edu_email();
