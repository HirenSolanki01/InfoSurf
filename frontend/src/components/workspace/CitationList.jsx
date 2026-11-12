import React from "react";
import { ExternalLink } from "lucide-react";
import { isSafeExternalUrl } from "../../services/api";

const CitationList = ({ citations = [], onCitationClick }) => {
  if (!citations || citations.length === 0) return null;

  return (
    <div className="response-sources-grounding">
      <div
        style={{
          fontSize: "0.75rem",
          fontFamily: "var(--font-mono)",
          color: "var(--text-muted)",
          textTransform: "uppercase",
          marginBottom: "10px",
        }}
      >
        Grounding Sources &amp; Citations ({citations.length})
      </div>
      <div style={{ display: "flex", flexWrap: "wrap", gap: "8px" }}>
        {citations.map((cite) => {
          const safeUrl = isSafeExternalUrl(cite.source_url) ? cite.source_url : null;
          return (
            <div
              key={`${cite.index}-${cite.doc_id ?? "doc"}-${cite.chunk_index ?? "chunk"}`}
              className="citation-card"
              style={{
                maxWidth: "340px",
                flexDirection: "column",
                alignItems: "flex-start",
                gap: "4px",
              }}
              title={cite.snippet || safeUrl || cite.name}
            >
              <div className="flex items-center gap-2" style={{ width: "100%" }}>
                <button
                  type="button"
                  onClick={() => onCitationClick && onCitationClick(cite)}
                  className="flex items-center gap-2"
                  style={{
                    flex: 1,
                    minWidth: 0,
                    background: "transparent",
                    border: "none",
                    padding: 0,
                    cursor: "pointer",
                    textAlign: "left",
                  }}
                >
                  <span className="citation-index">[{cite.index}]</span>
                  <span
                    style={{
                      fontWeight: "600",
                      color: "var(--text-primary)",
                      overflow: "hidden",
                      textOverflow: "ellipsis",
                      whiteSpace: "nowrap",
                    }}
                  >
                    {cite.name}
                  </span>
                </button>
                <span
                  style={{
                    color: "var(--text-muted)",
                    fontSize: "0.72rem",
                    marginLeft: "auto",
                    whiteSpace: "nowrap",
                  }}
                >
                  {cite.page ? `p.${cite.page} · ` : ""}
                  {cite.source_type}
                </span>
                {safeUrl && (
                  <a
                    href={safeUrl}
                    target="_blank"
                    rel="noopener noreferrer"
                    aria-label={`Open external link for ${cite.name}`}
                    className="text-cyan-400"
                    onClick={(e) => e.stopPropagation()}
                  >
                    <ExternalLink size={12} />
                  </a>
                )}
              </div>
              {cite.snippet && (
                <div
                  style={{
                    fontSize: "0.74rem",
                    color: "var(--text-secondary)",
                    lineHeight: "1.4",
                    display: "-webkit-box",
                    WebkitLineClamp: 2,
                    WebkitBoxOrient: "vertical",
                    overflow: "hidden",
                  }}
                >
                  {cite.snippet}
                </div>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
};

export default CitationList;
