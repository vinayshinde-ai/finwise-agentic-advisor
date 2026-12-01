import ReactMarkdown from "react-markdown";
import type { ChatMessage as ChatMessageType } from "../lib/agent";
import { sanitizeHtml } from "../lib/sanitizer";

interface ChatMessageProps {
  message: ChatMessageType;
}

export default function ChatMessage({ message }: ChatMessageProps) {
  const isUser = message.role === "user";

  return (
    <div className={`message ${isUser ? "user" : "assistant"}`}>
      <div className="message-avatar" aria-hidden="true">
        {isUser ? "👤" : "✨"}
      </div>
      <div className="message-bubble">
        <div className="message-sender">{isUser ? "You" : "Financial AI Advisor"}</div>
        {isUser ? (
          <p style={{ whiteSpace: "pre-wrap" }}>{message.content}</p>
        ) : (
          <ReactMarkdown>{sanitizeHtml(message.content || "")}</ReactMarkdown>
        )}
        <p className="message-time">
          {message.timestamp.toLocaleTimeString([], {
            hour: "2-digit",
            minute: "2-digit",
          })}
        </p>
      </div>
    </div>
  );
}
