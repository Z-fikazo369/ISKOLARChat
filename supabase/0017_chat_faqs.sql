-- Staff-managed FAQs shown as quick-answer bubbles in the student chat.
CREATE TABLE IF NOT EXISTS chat_faqs (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  question TEXT NOT NULL CHECK (char_length(btrim(question)) BETWEEN 3 AND 300),
  answer TEXT NOT NULL CHECK (char_length(btrim(answer)) BETWEEN 3 AND 5000),
  is_active BOOLEAN NOT NULL DEFAULT TRUE,
  display_order INTEGER NOT NULL DEFAULT 0 CHECK (display_order >= 0),
  created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);

CREATE INDEX IF NOT EXISTS chat_faqs_active_order_idx
  ON chat_faqs (display_order, created_at)
  WHERE is_active = TRUE;

ALTER TABLE chat_faqs ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE chat_faqs FROM anon, authenticated;
GRANT SELECT, INSERT, UPDATE ON TABLE chat_faqs TO service_role;

INSERT INTO chat_faqs (id, question, answer, display_order)
VALUES
  (
    'f6ba38f0-3158-45f1-9c8a-6b7059870001',
    'What are the admission requirements?',
    'Admission requirements can vary by campus, program, and application period. Please check the latest official Isabela State University admissions announcement or contact the Admissions Office before preparing your documents. If you share your campus and program, I can help you look for the relevant information.',
    1
  ),
  (
    'f6ba38f0-3158-45f1-9c8a-6b7059870002',
    'How do I enroll?',
    'Enrollment steps, schedules, and requirements may vary by campus and semester. Please follow the latest official instructions from your campus Registrar and academic adviser. You can also ask me a specific enrollment question and I will search the university information available to me.',
    2
  )
ON CONFLICT (id) DO NOTHING;

CREATE OR REPLACE FUNCTION set_chat_faq_updated_at()
RETURNS TRIGGER
LANGUAGE plpgsql
SET search_path = ''
AS $$
BEGIN
  NEW.updated_at = clock_timestamp();
  RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS chat_faqs_set_updated_at ON chat_faqs;
CREATE TRIGGER chat_faqs_set_updated_at
BEFORE UPDATE ON chat_faqs
FOR EACH ROW
EXECUTE FUNCTION set_chat_faq_updated_at();
