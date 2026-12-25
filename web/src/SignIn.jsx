import { useEffect, useRef, useState } from "react";
import { api } from "./api.js";

const GOOGLE_SCRIPT = "https://accounts.google.com/gsi/client";

// Google Identity Services draws the button and, after the user picks an
// account, hands us an ID token (a JWT signed by Google). We never check it
// here: the server verifies the signature and audience, then sets the cookie.
export default function SignIn({ onSignedIn }) {
  const [config, setConfig] = useState(null);
  const [error, setError] = useState("");
  const [email, setEmail] = useState("");
  const buttonRef = useRef(null);

  useEffect(() => {
    api("GET", "/config").then(setConfig, (e) => setError(e.message));
  }, []);

  useEffect(() => {
    if (!config?.google_client_id) return;
    const script = document.createElement("script");
    script.src = GOOGLE_SCRIPT;
    script.async = true;
    script.onload = () => {
      window.google.accounts.id.initialize({
        client_id: config.google_client_id,
        callback: async ({ credential }) => {
          try {
            onSignedIn(await api("POST", "/auth/google", { credential }));
          } catch (e) {
            setError(e.message);
          }
        },
      });
      window.google.accounts.id.renderButton(buttonRef.current, { theme: "outline", size: "large" });
    };
    document.head.appendChild(script);
    return () => script.remove();
  }, [config, onSignedIn]);

  async function devSignIn(event) {
    event.preventDefault();
    try {
      onSignedIn(await api("POST", "/auth/dev", { email }));
    } catch (e) {
      setError(e.message);
    }
  }

  return (
    <div className="signin card">
      <h1>SplitHelp</h1>
      <p className="muted">Split group expenses and ask questions about them.</p>
      {config?.google_client_id ? (
        <div ref={buttonRef} className="google-button" />
      ) : (
        config && <p className="muted small">Google sign-in isn't set up (GOOGLE_CLIENT_ID is empty).</p>
      )}
      {config?.dev_login && (
        <form onSubmit={devSignIn} className="stack">
          <label>
            Developer sign-in (local only)
            <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} placeholder="ishan@example.com" required />
          </label>
          <button type="submit">Sign in</button>
        </form>
      )}
      {error && <p className="error">{error}</p>}
    </div>
  );
}
