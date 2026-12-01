import { useState, useRef, useEffect, useCallback } from "react";
import Head from "next/head";
import ChatInput from "../src/components/ChatInput";
import ChatMessage from "../src/components/ChatMessage";
import LoginForm from "../src/components/LoginForm";
import Icon, { IconName } from "../src/components/Icons";
import { BRAND } from "../src/lib/brand";
import {
  signIn,
  signOut,
  isAuthenticated,
  getAccessToken,
  setOnSessionExpired,
  preserveConversationHistory,
  restoreConversationHistory,
  clearConversationHistory,
  getUserId,
  getUsername,
  ChatMessage as AuthChatMessage,
} from "../src/lib/auth";
import {
  sendMessage,
  generateSessionId,
  ChatMessage as ChatMessageType,
  WafErrorInfo,
} from "../src/lib/agent";

const SUGGESTIONS: { icon: IconName; label: string; text: string }[] = [
  { icon: "wallet", label: "Budget", text: "Create a monthly budget for $6,000 income" },
  { icon: "trend", label: "Stocks", text: "Analyze AAPL and MSFT stock performance" },
  { icon: "pie", label: "Portfolio", text: "Build a conservative portfolio for $25K" },
  { icon: "compare", label: "Compare", text: "Compare NVDA, TSLA, and META over 6 months" },
  { icon: "book", label: "Policy", text: "What does cyber liability insurance cover?" },
  { icon: "shield", label: "Planning", text: "How should I allocate savings for insurance premiums?" },
];

const CAPABILITIES: { icon: IconName; title: string; text: string }[] = [
  { icon: "wallet", title: "Budget planning", text: "50/30/20 budgets and spending analysis" },
  { icon: "trend", title: "Investment analysis", text: "Live stock research and portfolios" },
  { icon: "book", title: "Policy knowledge", text: "Cited answers from approved documents" },
];

export default function Home() {
  const [messages, setMessages] = useState<ChatMessageType[]>([]);
  const [isStreaming, setIsStreaming] = useState(false);
  const [loggedIn, setLoggedIn] = useState(false);
  const [authError, setAuthError] = useState<string | null>(null);
  const [sessionExpired, setSessionExpired] = useState(false);
  const [authChecked, setAuthChecked] = useState(false);
  const [sessionId, setSessionId] = useState(generateSessionId);
  const [rateLimitCountdown, setRateLimitCountdown] = useState<number>(0);
  const countdownRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const chatEndRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    // Check in-memory auth state on mount
    setLoggedIn(isAuthenticated());
    setAuthChecked(true);

    // Restore any preserved conversation history from a prior session expiry
    const restored = restoreConversationHistory();
    if (restored && restored.length > 0) {
      const restoredMessages: ChatMessageType[] = restored.map((m) => ({
        ...m,
        timestamp: new Date(m.timestamp),
      }));
      setMessages(restoredMessages);
    }
  }, []);

  // Wire the session-expiry callback so expiry surfaces without a send-first.
  // handleSessionExpired() in auth.ts preserves messages before invoking this,
  // and restoreConversationHistory (mount effect) repopulates them on re-login.
  useEffect(() => {
    setOnSessionExpired(() => {
      setLoggedIn(false);
      setSessionExpired(true);
    });
    return () => setOnSessionExpired(null);
  }, []);

  // Cleanup countdown timer on unmount
  useEffect(() => {
    return () => {
      if (countdownRef.current) {
        clearInterval(countdownRef.current);
      }
    };
  }, []);

  useEffect(() => {
    chatEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  // Preserve conversation history whenever messages change
  useEffect(() => {
    if (messages.length > 0) {
      const serializable: AuthChatMessage[] = messages.map((m) => ({
        id: m.id,
        role: m.role,
        content: m.content,
        timestamp: m.timestamp instanceof Date ? m.timestamp.toISOString() : String(m.timestamp),
      }));
      preserveConversationHistory(serializable);
    }
  }, [messages]);

  // Start a fresh conversation: empty chat window and a new AgentCore session.
  // Long-term memory (facts/preferences) is keyed by user, not session, so it
  // carries over into the new chat.
  const startNewChat = useCallback(() => {
    setMessages([]);
    clearConversationHistory();
    setSessionId(generateSessionId());
  }, []);

  const handleLogin = async (username: string, password: string) => {
    setAuthError(null);
    try {
      await signIn(username, password);
      // Re-login after a token expiry continues the same chat; any other
      // sign-in starts from a clean chat.
      if (!sessionExpired) {
        startNewChat();
      }
      setSessionExpired(false);
      setLoggedIn(true);
    } catch (err: unknown) {
      const errorMessage =
        err instanceof Error ? err.message : "Authentication failed";
      setAuthError(errorMessage);
    }
  };

  const handleLogout = () => {
    signOut();
    setLoggedIn(false);
    startNewChat();
  };

  const startRateLimitCountdown = useCallback((seconds: number) => {
    // Clear any existing countdown
    if (countdownRef.current) {
      clearInterval(countdownRef.current);
    }
    setRateLimitCountdown(seconds);
    countdownRef.current = setInterval(() => {
      setRateLimitCountdown((prev) => {
        if (prev <= 1) {
          if (countdownRef.current) {
            clearInterval(countdownRef.current);
            countdownRef.current = null;
          }
          return 0;
        }
        return prev - 1;
      });
    }, 1000);
  }, []);

  const handleSend = useCallback(
    async (content: string) => {
      if (!loggedIn) return;

      let accessToken: string;
      try {
        accessToken = await getAccessToken();
      } catch {
        // Session expired via the send path. The onSessionExpired callback
        // already flips state; set it here too in case the callback was unset.
        setLoggedIn(false);
        setSessionExpired(true);
        return;
      }

      const userMessage: ChatMessageType = {
        id: Date.now().toString(36) + Math.random().toString(36).substring(2),
        role: "user",
        content,
        timestamp: new Date(),
      };

      const assistantMessage: ChatMessageType = {
        id: Date.now().toString(36) + Math.random().toString(36).substring(2) + "a",
        role: "assistant",
        content: "",
        timestamp: new Date(),
      };

      setMessages((prev) => [...prev, userMessage, assistantMessage]);
      setIsStreaming(true);

      sendMessage(
        content,
        accessToken,
        sessionId,
        getUserId() || "default_user",
        (chunk) => {
          setMessages((prev) => {
            const updated = [...prev];
            const last = updated[updated.length - 1];
            if (last.role === "assistant") {
              updated[updated.length - 1] = {
                ...last,
                content: chunk,
              };
            }
            return updated;
          });
        },
        () => setIsStreaming(false),
        (error, wafError?: WafErrorInfo) => {
          // Start countdown timer for rate limit responses
          if (wafError?.status === 429 && wafError.retryAfterSeconds) {
            startRateLimitCountdown(wafError.retryAfterSeconds);
          }

          setMessages((prev) => {
            const updated = [...prev];
            const last = updated[updated.length - 1];
            if (last.role === "assistant") {
              updated[updated.length - 1] = {
                ...last,
                content: `❌ Error: ${error}`,
              };
            }
            return updated;
          });
          setIsStreaming(false);
        }
      );
    },
    [loggedIn, sessionId, startRateLimitCountdown]
  );

  if (!authChecked) {
    return (
      <div className="loading" role="status">
        <span className="spinner dark" aria-hidden="true" />
        Loading…
      </div>
    );
  }

  if (!loggedIn) {
    return (
      <>
        <Head>
          <title>Sign in — {BRAND.title}</title>
        </Head>
        {sessionExpired && (
          <div className="session-expired-banner" role="alert">
            Your session expired. Please sign in again.
          </div>
        )}
        <LoginForm onLogin={handleLogin} error={authError} />
      </>
    );
  }

  const userLabel = getUsername() || "Signed in";

  return (
    <>
      <Head>
        <title>{BRAND.title} — {BRAND.tagline}</title>
      </Head>
      <div className="app-shell">
        {/* Sidebar */}
        <aside className="sidebar">
          <div className="brand-row">
            <div className="brand-logo">{BRAND.logoText}</div>
            <div>
              <div className="brand-name">{BRAND.productName}</div>
              <div className="brand-client">{BRAND.clientName || BRAND.tagline}</div>
            </div>
          </div>

          <button className="new-chat-btn" onClick={startNewChat} disabled={isStreaming}>
            <Icon name="plus" size={16} /> New chat
          </button>

          <nav className="capabilities" aria-label="Capabilities">
            <div className="section-label">Specialist agents</div>
            {CAPABILITIES.map((c) => (
              <div key={c.title} className="capability">
                <span className="cap-icon"><Icon name={c.icon} size={16} /></span>
                <div>
                  <strong>{c.title}</strong>
                  <span>{c.text}</span>
                </div>
              </div>
            ))}
          </nav>

          <div className="sidebar-footer">
            <div className="status-row">
              <span className="status-dot" /> AgentCore Runtime · {BRAND.regionLabel}
            </div>
            <div className="status-row">
              <Icon name="shield" size={14} /> Bedrock Guardrails active
            </div>
            <div className="user-row">
              <div className="user-avatar">{userLabel.charAt(0).toUpperCase()}</div>
              <span className="user-name" title={userLabel}>{userLabel}</span>
              <button className="icon-btn" onClick={handleLogout} aria-label="Sign out" title="Sign out">
                <Icon name="logout" size={16} />
              </button>
            </div>
          </div>
        </aside>

        {/* Main */}
        <div className="main">
          <header className="topbar">
            <div className="topbar-title">
              <div className="brand-logo small mobile-only">{BRAND.logoText}</div>
              <div>
                <h1>{BRAND.tagline}</h1>
                <p>Budget planning · Investment analysis · Policy guidance</p>
              </div>
            </div>
            <div className="topbar-actions">
              <span className="pill"><span className="status-dot" /> Online</span>
              <button className="ghost-btn mobile-only" onClick={startNewChat} disabled={isStreaming} aria-label="New chat">
                <Icon name="plus" size={16} />
              </button>
              <button className="ghost-btn mobile-only" onClick={handleLogout} aria-label="Sign out">
                <Icon name="logout" size={16} />
              </button>
            </div>
          </header>

          <main className="chat-area">
            <div className="chat-inner">
              {messages.length === 0 && (
                <section className="welcome">
                  <div className="welcome-badge"><Icon name="sparkle" size={14} /> Multi-agent AI on Amazon Bedrock</div>
                  <h2>How can I help with your finances today?</h2>
                  <p>
                    Ask about budgets, investments or your insurance policy. Specialist agents work
                    together and cite their sources.
                  </p>
                  <div className="suggestions">
                    {SUGGESTIONS.map((s) => (
                      <button key={s.text} className="suggestion" onClick={() => handleSend(s.text)}>
                        <span className="suggestion-icon"><Icon name={s.icon} size={18} /></span>
                        <span className="suggestion-text">
                          <span className="suggestion-label">{s.label}</span>
                          {s.text}
                        </span>
                      </button>
                    ))}
                  </div>
                </section>
              )}

              {messages.map((msg) => (
                <ChatMessage key={msg.id} message={msg} />
              ))}

              {isStreaming && (
                <div className="streaming" role="status">
                  <div className="message-avatar" aria-hidden="true"><Icon name="sparkle" size={16} /></div>
                  <div className="typing">
                    <span className="dot" /><span className="dot" /><span className="dot" />
                    <span className="typing-label">Agents are working on your answer…</span>
                  </div>
                </div>
              )}

              <div ref={chatEndRef} />
            </div>
          </main>

          <div className="input-area">
            <div className="input-inner">
              {rateLimitCountdown > 0 && (
                <div className="rate-limit-banner" role="alert">
                  Rate limit reached. You can send a new message in {rateLimitCountdown} second{rateLimitCountdown !== 1 ? "s" : ""}.
                </div>
              )}
              <ChatInput onSend={handleSend} disabled={isStreaming || rateLimitCountdown > 0} />
              <p className="disclaimer">
                AI-generated guidance for information only. It is not financial advice; consult a licensed advisor before making decisions.
              </p>
            </div>
          </div>
        </div>
      </div>
    </>
  );
}
