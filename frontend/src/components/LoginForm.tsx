import { useState } from "react";
import Icon from "./Icons";
import { BRAND } from "../lib/brand";

interface LoginFormProps {
  onLogin: (username: string, password: string) => Promise<void>;
  error: string | null;
}

const HIGHLIGHTS = [
  { icon: "book" as const, title: "Grounded answers", text: "Policy and product answers cite their source document." },
  { icon: "shield" as const, title: "Responsible AI", text: "Bedrock Guardrails screen every request and response." },
  { icon: "lock" as const, title: "Secure by design", text: "Cognito authentication and isolated sessions." },
];

export default function LoginForm({ onLogin, error }: LoginFormProps) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [loading, setLoading] = useState(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    try {
      await onLogin(username, password);
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="login-page">
      <aside className="login-hero">
        <div className="brand-row">
          <div className="brand-logo">{BRAND.logoText}</div>
          <div>
            <div className="brand-name">{BRAND.productName}</div>
            {BRAND.clientName && <div className="brand-client">for {BRAND.clientName}</div>}
          </div>
        </div>

        <div className="hero-copy">
          <h1>Financial guidance your customers can trust.</h1>
          <p>
            Budget planning, investment analysis and policy questions, answered by a team of
            specialist AI agents on Amazon Bedrock.
          </p>
        </div>

        <ul className="hero-highlights">
          {HIGHLIGHTS.map((h) => (
            <li key={h.title}>
              <span className="hl-icon"><Icon name={h.icon} size={18} /></span>
              <div>
                <strong>{h.title}</strong>
                <span>{h.text}</span>
              </div>
            </li>
          ))}
        </ul>

        <div className="hero-footer">Powered by Amazon Bedrock AgentCore</div>
      </aside>

      <main className="login-panel">
        <div className="login-card">
          <div className="login-card-logo brand-logo">{BRAND.logoText}</div>
          <h2>Welcome back</h2>
          <p className="subtitle">Sign in to {BRAND.title}</p>

          <form onSubmit={handleSubmit} noValidate={false}>
            <label htmlFor="username">Username or email</label>
            <input
              id="username"
              type="text"
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              placeholder="you@company.com"
              required
              autoComplete="username"
            />

            <label htmlFor="password">Password</label>
            <div className="password-field">
              <input
                id="password"
                type={showPassword ? "text" : "password"}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="Enter your password"
                required
                autoComplete="current-password"
              />
              <button
                type="button"
                className="reveal-btn"
                onClick={() => setShowPassword((v) => !v)}
                aria-label={showPassword ? "Hide password" : "Show password"}
              >
                <Icon name={showPassword ? "eyeOff" : "eye"} size={18} />
              </button>
            </div>

            {error && <div className="form-error" role="alert">{error}</div>}

            <button type="submit" disabled={loading} className="submit-btn">
              {loading ? <span className="spinner" aria-hidden="true" /> : null}
              {loading ? "Signing in…" : "Sign in"}
            </button>
          </form>

          <p className="login-note">
            <Icon name="lock" size={14} /> Protected by Amazon Cognito
          </p>
        </div>
      </main>
    </div>
  );
}
