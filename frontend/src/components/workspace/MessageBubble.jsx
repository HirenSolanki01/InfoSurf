import React, { useState, useMemo } from "react";
import ReactMarkdown from "react-markdown";
import rehypeSanitize from "rehype-sanitize";
import { Copy, Check } from "lucide-react";
import { isSafeExternalUrl } from "../../services/api";
import CitationList from "./CitationList";

const CodeBlock = ({ code, language = "code" }) => {
  const [copied, setCopied] = useState(false);

  const handleCopy = () => {
    navigator.clipboard?.writeText(code);
    setCopied(true);
    setTimeout(() => setCopied(false), 1500);
  };

  return (
    <div className="code-block-container">
      <div className="code-block-header">
        <span>{language}</span>
        <button
          type="button"
          className="icon-btn flex items-center gap-1 text-xs"
          onClick={handleCopy}
          aria-label="Copy code block"
        >
          {copied ? <Check size={12} className="text-emerald-400" /> : <Copy size={12} />}
          <span>{copied ? "Copied" : "Copy"}</span>
        </button>
      </div>
      <pre>
        <code>{code}</code>
      </pre>
    </div>
  );
};

function renderTextWithCitations(node, citations, onCitationClick) {
  if (typeof node === "string") {
    const parts = node.split(/(\[\d+\])/g);
    if (parts.length === 1) return node;
    return parts.map((part, idx) => {
      const match = part.match(/^\[(\d+)\]$/);
      if (!match) return part;
      const citeNum = parseInt(match[1], 10);
      const matchedCite = citations.find((c) => c.index === citeNum);
      const pageLabel = matchedCite?.page ? ` · p.${matchedCite.page}` : "";
      return (
        <button
          key={`cite-${idx}-${citeNum}`}
          type="button"
          className="citation-badge"
          title={
            matchedCite
              ? `${matchedCite.name}${pageLabel}: ${matchedCite.snippet || ""}`
              : `Source [${citeNum}]`
          }
          onClick={() => onCitationClick && onCitationClick(matchedCite)}
        >
          [{citeNum}]
        </button>
      );
    });
  }

  if (Array.isArray(node)) {
    return node.map((child, i) => (
      <React.Fragment key={i}>
        {renderTextWithCitations(child, citations, onCitationClick)}
      </React.Fragment>
    ));
  }

  return node;
}

const MessageBubble = ({ message, onCitationClick }) => {
  const [copiedAnswer, setCopiedAnswer] = useState(false);
  const {
    role,
    content = "",
    citations = [],
    provider_used: providerUsed = null,
    is_offline_mode: isOfflineMode = false,
    streaming = false,
  } = message;

  const markdownComponents = useMemo(
    () => ({
      a({ href, children }) {
        if (!isSafeExternalUrl(href)) {
          return <span>{children}</span>;
        }
        return (
          <a href={href} target="_blank" rel="noopener noreferrer">
            {children}
          </a>
        );
      },
      pre({ children }) {
        const codeChild = React.Children.toArray(children)[0];
        if (React.isValidElement(codeChild)) {
          const className = codeChild.props?.className || "";
          const langMatch = /language-([a-zA-Z0-9_-]+)/.exec(className);
          const codeText = String(codeChild.props?.children || "").replace(/\n$/, "");
          return <CodeBlock code={codeText} language={langMatch ? langMatch[1] : "code"} />;
        }
        return <pre>{children}</pre>;
      },
      p({ children }) {
        return <p>{renderTextWithCitations(children, citations || [], onCitationClick)}</p>;
      },
      li({ children }) {
        return <li>{renderTextWithCitations(children, citations || [], onCitationClick)}</li>;
      },
    }),
    [citations, onCitationClick],
  );

  if (role === "user") {
    return (
      <div className="research-message-row">
        <div className="user-query-card">{content}</div>
      </div>
    );
  }

  const handleCopyAll = () => {
    navigator.clipboard?.writeText(content);
    setCopiedAnswer(true);
    setTimeout(() => setCopiedAnswer(false), 1500);
  };

  return (
    <div className="research-message-row">
      <div className="assistant-response-paper">
        <div className="response-paper-header">
          <div className="flex items-center gap-2" style={{ flexWrap: "wrap" }}>
            <div
              style={{
                width: 22,
                height: 22,
                borderRadius: "50%",
                background: "var(--gradient-accent)",
                display: "flex",
                alignItems: "center",
                justifyContent: "center",
                fontSize: "0.7rem",
                fontWeight: "800",
                color: "#fff",
              }}
            >
              AI
            </div>
            <span
              style={{
                fontSize: "0.84rem",
                fontWeight: "700",
                color: "var(--accent-cyan)",
                letterSpacing: "0.02em",
              }}
            >
              InfoSurf Research Synthesis
            </span>
            {(isOfflineMode || providerUsed === "local") && (
              <span
                className="status-badge"
                style={{
                  fontSize: "0.68rem",
                  background: "rgba(245, 158, 11, 0.14)",
                  color: "#fbbf24",
                  border: "1px solid rgba(245, 158, 11, 0.3)",
                }}
                title="Non-generative offline extractive keyword matching"
              >
                Offline Extractive Mode
              </span>
            )}
            {providerUsed && providerUsed !== "local" && (
              <span
                className="status-badge"
                style={{
                  fontSize: "0.68rem",
                  background: "rgba(0, 210, 255, 0.1)",
                  color: "var(--accent-cyan)",
                  border: "1px solid rgba(0, 210, 255, 0.25)",
                  textTransform: "capitalize",
                }}
              >
                {providerUsed}
              </span>
            )}
            {streaming && (
              <span
                style={{
                  fontSize: "0.7rem",
                  color: "var(--text-muted)",
                  fontFamily: "var(--font-mono)",
                }}
              >
                streaming...
              </span>
            )}
          </div>

          <button
            type="button"
            className="icon-btn flex items-center gap-1 text-xs"
            onClick={handleCopyAll}
            title="Copy response"
            aria-label="Copy response"
          >
            {copiedAnswer ? (
              <Check size={13} className="text-emerald-400" />
            ) : (
              <Copy size={13} />
            )}
            <span>{copiedAnswer ? "Copied" : "Copy"}</span>
          </button>
        </div>

        <div className="response-paper-body markdown-body">
          <ReactMarkdown rehypePlugins={[rehypeSanitize]} components={markdownComponents}>
            {content}
          </ReactMarkdown>
        </div>

        <CitationList citations={citations} onCitationClick={onCitationClick} />
      </div>
    </div>
  );
};

export default MessageBubble;
