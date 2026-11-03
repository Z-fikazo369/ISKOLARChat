import { useEffect, useRef } from "react";

// Cloudflare Turnstile, verified by Supabase Auth itself (Authentication →
// Bot and Abuse Protection → Enable Captcha protection). Set
// VITE_TURNSTILE_SITE_KEY in .env.local to turn it on; without a key the widget
// renders nothing and sign-in works as before.
const SITE_KEY = import.meta.env.VITE_TURNSTILE_SITE_KEY;
const SCRIPT_URL = "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit";

export const captchaEnabled = Boolean(SITE_KEY);

let scriptPromise = null;
function loadTurnstile() {
  if (window.turnstile) return Promise.resolve(window.turnstile);
  if (!scriptPromise) {
    scriptPromise = new Promise((resolve, reject) => {
      const script = document.createElement("script");
      script.src = SCRIPT_URL;
      script.async = true;
      script.onload = () => resolve(window.turnstile);
      script.onerror = () => {
        scriptPromise = null;
        reject(new Error("Could not load the captcha. Check your connection and reload."));
      };
      document.head.appendChild(script);
    });
  }
  return scriptPromise;
}

/**
 * Renders the Turnstile widget and reports its token through `onToken`
 * (null when it expires or fails). A token is valid for ONE auth request, so
 * change `resetSignal` after each request to get a fresh one.
 */
export default function Captcha({ onToken, resetSignal = 0 }) {
  const containerRef = useRef(null);
  const widgetRef = useRef(null);
  const onTokenRef = useRef(onToken);
  onTokenRef.current = onToken;

  useEffect(() => {
    if (!captchaEnabled) return undefined;
    let cancelled = false;
    loadTurnstile()
      .then((turnstile) => {
        if (cancelled || !containerRef.current) return;
        widgetRef.current = turnstile.render(containerRef.current, {
          sitekey: SITE_KEY,
          callback: (token) => onTokenRef.current(token),
          "expired-callback": () => onTokenRef.current(null),
          "error-callback": () => onTokenRef.current(null),
        });
      })
      .catch(() => onTokenRef.current(null));
    return () => {
      cancelled = true;
      if (widgetRef.current != null && window.turnstile) {
        window.turnstile.remove(widgetRef.current);
      }
      widgetRef.current = null;
    };
  }, []);

  useEffect(() => {
    if (resetSignal && widgetRef.current != null && window.turnstile) {
      onTokenRef.current(null);
      window.turnstile.reset(widgetRef.current);
    }
  }, [resetSignal]);

  if (!captchaEnabled) return null;
  return (
    <div
      ref={containerRef}
      style={{ display: "flex", justifyContent: "center", margin: "4px 0 12px" }}
    />
  );
}
