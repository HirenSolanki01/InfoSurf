import React from "react";
import { Compass, Trash2 } from "lucide-react";

const WorkspaceList = ({
  workspaces,
  activeWorkspace,
  loadingWorkspaces,
  workspaceError,
  onSelectWorkspace,
  onRequestDeleteWorkspace,
  onRetryLoad,
}) => {
  if (loadingWorkspaces && workspaces.length === 0) {
    return (
      <p className="text-xs text-secondary" style={{ padding: "8px" }}>
        Loading workspaces...
      </p>
    );
  }

  if (workspaceError && workspaces.length === 0) {
    return (
      <div style={{ padding: "8px" }}>
        <p className="text-xs" style={{ color: "#f87171", marginBottom: "6px" }}>
          {workspaceError}
        </p>
        {onRetryLoad && (
          <button type="button" className="btn btn-secondary" onClick={onRetryLoad}>
            Retry
          </button>
        )}
      </div>
    );
  }

  if (workspaces.length === 0) {
    return (
      <p className="text-xs text-secondary" style={{ padding: "8px" }}>
        No matching workspaces.
      </p>
    );
  }

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: "3px" }} role="list">
      {workspaces.map((ws) => {
        const isActive = activeWorkspace?.id === ws.id;
        return (
          <div
            key={ws.id}
            role="listitem"
            className={`workspace-item ${isActive ? "active" : ""}`}
          >
            <button
              type="button"
              onClick={() => onSelectWorkspace(ws)}
              aria-current={isActive ? "page" : undefined}
              className="flex items-center gap-2"
              style={{
                flex: 1,
                minWidth: 0,
                background: "transparent",
                border: "none",
                color: "inherit",
                textAlign: "left",
                cursor: "pointer",
                padding: 0,
              }}
            >
              <Compass size={15} className="shrink-0" />
              <span
                style={{
                  whiteSpace: "nowrap",
                  overflow: "hidden",
                  textOverflow: "ellipsis",
                }}
              >
                {ws.name}
              </span>
            </button>
            <button
              type="button"
              className="workspace-delete-btn"
              onClick={(e) => {
                e.stopPropagation();
                onRequestDeleteWorkspace(ws);
              }}
              title="Delete workspace"
              aria-label={`Delete workspace ${ws.name}`}
            >
              <Trash2 size={13} />
            </button>
          </div>
        );
      })}
    </div>
  );
};

export default WorkspaceList;
