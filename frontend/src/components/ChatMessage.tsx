import { useState } from "react";
import ReactMarkdown from "react-markdown";
import gfm from "remark-gfm";
import type { ChatMessage as ChatMessageType } from "../lib/agent";
import { sanitizeHtml } from "../lib/sanitizer";
import { BRAND } from "../lib/brand";
import Icon from "./Icons";

interface ChatMessageProps {
  message: ChatMessageType;
}

export default function ChatMessage({ message }: ChatMessageProps) {
  const isUser = message.role === "user";
  const [copied, setCopied] = useState(false);

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(message.content);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      /* clipboard unavailable; ignore */
    }
  };

  if (!isUser && !message.content) return null;

  return (
    <div className={`message ${isUser ? "user" : "assistant"}`}>
      {!isUser && (
        <div className="message-avatar" aria-hidden="true">
          <Icon name="sparkle" size={16} />
        </div>
      )}
      <div className="message-body">
        <div className="message-meta">
          <span className="message-sender">{isUser ? "You" : `${BRAND.productName} Advisor`}</span>
          <span className="message-time">
            {message.timestamp.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}
          </span>
        </div>
        <div className="message-bubble">
          {isUser ? (
            <p style={{ whiteSpace: "pre-wrap" }}>{message.content}</p>
          ) : (
            <div className="markdown">
              <ReactMarkdown remarkPlugins={[gfm]}>{sanitizeHtml(message.content || "")}</ReactMarkdown>
            </div>
          )}
        </div>
        {!isUser && (
          <div className="message-actions">
            <button type="button" onClick={handleCopy} aria-label="Copy response">
              <Icon name={copied ? "check" : "copy"} size={14} />
              {copied ? "Copied" : "Copy"}
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
