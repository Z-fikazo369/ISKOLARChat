import { useState, useEffect } from "react";
import { useNavigate, Link } from "react-router-dom";
import { MailCheck } from "lucide-react";
import { supabase } from "../../lib/supabaseClient";
import { useAuth } from "../../context/AuthContext";
import { useTitle } from "../../hooks/useTitle";
import Captcha, { captchaEnabled } from "../../components/Captcha";

const GoogleIcon = () => (
  <svg width="18" height="18" viewBox="0 0 18 18" xmlns="http://www.w3.org/2000/svg">
    <path fill="#4285F4" d="M17.64 9.2c0-.637-.057-1.251-.164-1.84H9v3.481h4.844c-.209 1.125-.843 2.078-1.796 2.717v2.258h2.908C16.657 14.013 17.64 11.705 17.64 9.2z"/>
    <path fill="#34A853" d="M9 18c2.43 0 4.467-.806 5.956-2.18l-2.908-2.259c-.806.54-1.837.86-3.048.86-2.344 0-4.328-1.584-5.036-3.711H.957v2.332A8.997 8.997 0 0 0 9 18z"/>
    <path fill="#FBBC05" d="M3.964 10.71A5.41 5.41 0 0 1 3.682 9c0-.593.102-1.17.282-1.71V4.958H.957A8.996 8.996 0 0 0 0 9c0 1.452.348 2.827.957 4.042l3.007-2.332z"/>
    <path fill="#EA4335" d="M9 3.58c1.321 0 2.508.454 3.44 1.345l2.582-2.58C13.463.891 11.426 0 9 0A8.997 8.997 0 0 0 .957 4.958L3.964 7.29C4.672 5.163 6.656 3.58 9 3.58z"/>
  </svg>
);

const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
// Matches Supabase Auth's default minimum interval between emails to one
// address; the server enforces it too, this only explains the wait.
const RESEND_COOLDOWN_SECONDS = 60;

function friendlyAuthError(err) {
  const message = err?.message || "";
  if (err?.status === 429 || /rate limit|only request this after|too many/i.test(message)) {
    return "Too many requests. Please wait a minute before trying again.";
  }
  if (/captcha/i.test(message)) {
    return "Please complete the captcha and try again.";
  }
  if (/expired|invalid/i.test(message) && /token|otp|code/i.test(message)) {
    return "That code is invalid or has expired. Request a new email and try again.";
  }
  return message || "Something went wrong. Please try again.";
}

export default function StudentLogin() {
  const navigate = useNavigate();
  const { refreshRole } = useAuth();
  useTitle("Sign in");
  // "start" = choose Google or email; "sent" = check your inbox
  const [step, setStep] = useState("start");
  const [email, setEmail] = useState("");
  const [code, setCode] = useState("");
  const [showCodeInput, setShowCodeInput] = useState(false);
  const [cooldown, setCooldown] = useState(0);
  const [captchaToken, setCaptchaToken] = useState(null);
  const [captchaReset, setCaptchaReset] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [info, setInfo] = useState("");

  useEffect(() => {
    if (cooldown <= 0) return undefined;
    const timer = setTimeout(() => setCooldown((seconds) => seconds - 1), 1000);
    return () => clearTimeout(timer);
  }, [cooldown]);

  const handleGoogleLogin = async () => {
    setLoading(true);
    setError("");
    try {
      const { error: oauthError } = await supabase.auth.signInWithOAuth({
        provider: "google",
        options: {
          redirectTo: `${window.location.origin}/auth/callback`,
        },
      });
      if (oauthError) throw oauthError;
    } catch (err) {
      setError(friendlyAuthError(err));
      setLoading(false);
    }
  };

  // Sends one email containing both a sign-in link and a one-time code. The
  // account is created on first use, so sign-in and sign-up are the same step.
  const sendEmail = async ({ isResend = false } = {}) => {
    const address = email.trim().toLowerCase();
    if (!EMAIL_RE.test(address)) {
      setError("Enter a valid email address.");
      return;
    }
    if (captchaEnabled && !captchaToken) {
      setError("Please complete the captcha first.");
      return;
    }
    setError("");
    setInfo("");
    setLoading(true);
    try {
      const { error: otpError } = await supabase.auth.signInWithOtp({
        email: address,
        options: {
          emailRedirectTo: `${window.location.origin}/auth/callback`,
          shouldCreateUser: true,
          captchaToken: captchaToken || undefined,
        },
      });
      if (otpError) throw otpError;
      setEmail(address);
      setStep("sent");
      setCooldown(RESEND_COOLDOWN_SECONDS);
      if (isResend) setInfo("A new email is on its way.");
    } catch (err) {
      setError(friendlyAuthError(err));
    } finally {
      setLoading(false);
      // A captcha token is valid for one request only.
      setCaptchaToken(null);
      setCaptchaReset((n) => n + 1);
    }
  };

  const handleEmailSubmit = (e) => {
    e.preventDefault();
    sendEmail();
  };

  const handleVerifyCode = async (e) => {
    e.preventDefault();
    const token = code.replace(/\s/g, "");
    if (!/^\d{6}$/.test(token)) {
      setError("Enter the 6-digit code from the email.");
      return;
    }
    setError("");
    setInfo("");
    setLoading(true);
    try {
      const { data, error: verifyError } = await supabase.auth.verifyOtp({
        email,
        token,
        type: "email",
      });
      if (verifyError) throw verifyError;

      // Ensure profile exists (in case it predates the DB trigger)
      const { data: profile } = await supabase
        .from("profiles")
        .select("role")
        .eq("id", data.user.id)
        .maybeSingle();
      if (!profile) {
        await supabase.from("profiles").insert({
          id: data.user.id,
          email: data.user.email,
          role: "student",
        });
      }

      await refreshRole(data.user.id);
      navigate("/student/dashboard");
    } catch (err) {
      setError(friendlyAuthError(err));
    } finally {
      setLoading(false);
    }
  };

  const handleDifferentEmail = () => {
    setStep("start");
    setCode("");
    setShowCodeInput(false);
    setCooldown(0);
    setCaptchaToken(null);
    setError("");
    setInfo("");
  };

  const s = {
    page: {
      background: "var(--background)",
      minHeight: "100vh",
      display: "flex",
      flexDirection: "column",
      alignItems: "center",
      justifyContent: "center",
      padding: "72px 20px 40px",
      position: "relative",
    },
    backBtn: {
      position: "absolute",
      top: "24px",
      left: "50%",
      transform: "translateX(-50%)",
      background: "none",
      border: "none",
      color: "var(--primary)",
      cursor: "pointer",
      fontSize: "14px",
      fontFamily: "inherit",
    },
    hero: {
      textAlign: "center",
      marginBottom: "32px",
      maxWidth: "560px",
    },
    heading: {
      fontFamily: "Georgia, 'Times New Roman', serif",
      fontSize: "clamp(34px, 6vw, 52px)",
      fontWeight: "400",
      lineHeight: 1.1,
      color: "var(--foreground)",
      margin: "0 0 14px",
    },
    tagline: {
      fontFamily: "Georgia, 'Times New Roman', serif",
      fontSize: "18px",
      color: "var(--muted-foreground)",
      margin: 0,
    },
    card: {
      background: "rgba(22, 163, 74, 0.03)",
      border: "1px solid rgba(22, 163, 74, 0.2)",
      borderRadius: "20px",
      padding: "32px",
      maxWidth: "440px",
      width: "100%",
      boxSizing: "border-box",
    },
    error: {
      background: "rgba(239, 68, 68, 0.1)",
      border: "1px solid rgba(239, 68, 68, 0.3)",
      color: "#f87171",
      padding: "12px 14px",
      borderRadius: "8px",
      fontSize: "13px",
      marginBottom: "16px",
    },
    info: {
      background: "rgba(22, 163, 74, 0.08)",
      border: "1px solid rgba(22, 163, 74, 0.25)",
      color: "var(--foreground)",
      padding: "10px 14px",
      borderRadius: "8px",
      fontSize: "13px",
      marginBottom: "16px",
      textAlign: "center",
    },
    googleBtn: {
      width: "100%",
      padding: "13px",
      background: "#fff",
      color: "#1f1f1f",
      border: "1px solid #e0e0e0",
      borderRadius: "10px",
      fontSize: "15px",
      fontWeight: "600",
      cursor: "pointer",
      display: "flex",
      alignItems: "center",
      justifyContent: "center",
      gap: "10px",
      fontFamily: "inherit",
    },
    divider: {
      textAlign: "center",
      color: "var(--muted-foreground)",
      margin: "18px 0",
      fontSize: "12px",
      letterSpacing: "1px",
    },
    input: {
      width: "100%",
      padding: "13px 14px",
      background: "rgba(22, 163, 74, 0.05)",
      border: "1px solid rgba(22, 163, 74, 0.25)",
      borderRadius: "10px",
      color: "var(--foreground)",
      fontSize: "15px",
      fontFamily: "inherit",
      boxSizing: "border-box",
      outline: "none",
      marginBottom: "12px",
    },
    primaryBtn: {
      width: "100%",
      padding: "13px",
      background: "var(--primary)",
      color: "#fff",
      border: "none",
      borderRadius: "10px",
      fontSize: "15px",
      fontWeight: "700",
      cursor: "pointer",
      fontFamily: "inherit",
    },
    fineprint: {
      textAlign: "center",
      fontSize: "12.5px",
      color: "var(--muted-foreground)",
      margin: "16px 0 0",
      lineHeight: 1.5,
    },
    link: {
      color: "var(--primary)",
      textDecoration: "none",
      fontWeight: "600",
    },
    sentIcon: {
      display: "flex",
      justifyContent: "center",
      marginBottom: "14px",
    },
    sentText: {
      textAlign: "center",
      fontSize: "14px",
      color: "var(--muted-foreground)",
      margin: "0 0 4px",
    },
    sentEmail: {
      textAlign: "center",
      fontSize: "15px",
      fontWeight: "700",
      color: "var(--foreground)",
      margin: "0 0 20px",
      wordBreak: "break-all",
    },
    linkBtn: {
      display: "block",
      margin: "0 auto 10px",
      background: "none",
      border: "none",
      color: "var(--primary)",
      fontSize: "14px",
      fontWeight: "600",
      textDecoration: "underline",
      textUnderlineOffset: "3px",
      cursor: "pointer",
      fontFamily: "inherit",
    },
    linkBtnDisabled: {
      color: "var(--muted-foreground)",
      textDecoration: "none",
      cursor: "not-allowed",
    },
  };

  return (
    <div style={s.page}>
      <button style={s.backBtn} onClick={() => navigate("/")}>
        ← Back to Home
      </button>

      <div style={s.hero}>
        <h1 style={s.heading}>Ask about ISU, anytime</h1>
        <p style={s.tagline}>Your student assistant for admission, enrollment, and campus policies</p>
      </div>

      <div style={s.card}>
        {error && <div style={s.error}>{error}</div>}
        {info && <div style={s.info}>{info}</div>}

        {step === "start" ? (
          <>
            <button
              style={{ ...s.googleBtn, opacity: loading ? 0.7 : 1 }}
              onClick={handleGoogleLogin}
              disabled={loading}
            >
              <GoogleIcon />
              Continue with Google
            </button>

            <div style={s.divider}>OR</div>

            <form onSubmit={handleEmailSubmit}>
              <input
                type="email"
                placeholder="Enter your email"
                autoComplete="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                style={s.input}
                disabled={loading}
              />
              <Captcha onToken={setCaptchaToken} resetSignal={captchaReset} />
              <button
                type="submit"
                style={{ ...s.primaryBtn, opacity: loading ? 0.7 : 1 }}
                disabled={loading}
              >
                {loading ? "Sending..." : "Continue with email"}
              </button>
            </form>

            <p style={s.fineprint}>
              New to IskolarChat? Your account is created the first time you continue.
              <br />
              Staff member?{" "}
              <Link to="/admin/login" style={s.link}>
                Admin sign-in
              </Link>
            </p>
          </>
        ) : (
          <>
            <div style={s.sentIcon}>
              <MailCheck size={30} color="var(--primary)" />
            </div>
            <p style={s.sentText}>To continue, click the link sent to</p>
            <p style={s.sentEmail}>{email}</p>

            {showCodeInput ? (
              <form onSubmit={handleVerifyCode} style={{ marginBottom: "16px" }}>
                <input
                  type="text"
                  inputMode="numeric"
                  autoComplete="one-time-code"
                  placeholder="6-digit code"
                  value={code}
                  onChange={(e) => setCode(e.target.value.replace(/\D/g, "").slice(0, 6))}
                  maxLength={6}
                  style={{ ...s.input, textAlign: "center", letterSpacing: "4px" }}
                  disabled={loading}
                  autoFocus
                />
                <button
                  type="submit"
                  style={{ ...s.primaryBtn, opacity: loading ? 0.7 : 1 }}
                  disabled={loading}
                >
                  {loading ? "Verifying..." : "Verify code"}
                </button>
              </form>
            ) : (
              <button style={s.linkBtn} onClick={() => setShowCodeInput(true)}>
                Enter verification code
              </button>
            )}

            {cooldown === 0 && (
              <Captcha onToken={setCaptchaToken} resetSignal={captchaReset} />
            )}
            <button
              style={{ ...s.linkBtn, ...(cooldown > 0 || loading ? s.linkBtnDisabled : {}) }}
              onClick={() => sendEmail({ isResend: true })}
              disabled={cooldown > 0 || loading}
            >
              {cooldown > 0 ? `Resend email (${cooldown}s)` : "Resend email"}
            </button>
            <button style={s.linkBtn} onClick={handleDifferentEmail} disabled={loading}>
              Use a different email
            </button>
          </>
        )}
      </div>
    </div>
  );
}
