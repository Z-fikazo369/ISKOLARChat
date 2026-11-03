import StudentLogin from "./StudentLogin";

// Email sign-in creates the account the first time a student continues, and
// Google sign-in does the same, so sign-up and sign-in share one page.
export default function StudentSignup() {
  return <StudentLogin />;
}
