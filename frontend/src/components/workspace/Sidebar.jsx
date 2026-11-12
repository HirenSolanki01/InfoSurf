import React from "react";
import { Plus, ChevronLeft, ChevronRight, Search, Compass } from "lucide-react";
import WorkspaceList from "./WorkspaceList";

const Sidebar = ({
  collapsed,
  onToggleCollapse,
  workspaces,
  visibleWorkspaces,
  activeWorkspace,
  loadingWorkspaces,
  workspaceError,
  workspaceSearch,
  onSearchChange,
  newWorkspaceName,
  onNewWorkspaceNameChange,
  creatingWorkspace,
  onSelectWorkspace,
  onOpenNewWorkspaceModal,
  onQuickCreateWorkspace,
  onRequestDeleteWorkspace,
  onRetryLoad,
}) => {
  return (
    <aside
      className={`workspace-sidebar ${collapsed ? "collapsed" : ""}`}
      aria-label="Workspaces sidebar"
    >
      <div className="sidebar-header">
        {!collapsed && (
          <button
            type="button"
            className="new-research-btn"
            onClick={onOpenNewWorkspaceModal}
            disabled={creatingWorkspace}
          >
            <Plus size={16} />
            <span>New Workspace</span>
          </button>
        )}
        <button
          type="button"
          className="icon-btn"
          onClick={onToggleCollapse}
          title={collapsed ? "Expand sidebar" : "Collapse sidebar"}
          aria-label={collapsed ? "Expand workspaces sidebar" : "Collapse workspaces sidebar"}
        >
          {collapsed ? <ChevronRight size={18} /> : <ChevronLeft size={18} />}
        </button>
      </div>

      {!collapsed ? (
        <div className="sidebar-scrollable">
          <div style={{ position: "relative" }}>
            <Search
              size={14}
              aria-hidden="true"
              style={{ position: "absolute", left: 10, top: 10, color: "var(--text-muted)" }}
            />
            <input
              type="text"
              aria-label="Filter workspaces"
              placeholder="Filter workspaces..."
              value={workspaceSearch}
              onChange={(e) => onSearchChange(e.target.value)}
              style={{
                width: "100%",
                background: "rgba(255,255,255,0.03)",
                border: "1px solid var(--border-subtle)",
                borderRadius: "var(--radius-sm)",
                padding: "7px 10px 7px 30px",
                fontSize: "0.82rem",
                color: "#fff",
                outline: "none",
              }}
            />
          </div>

          <div>
            <div className="section-label">Your Workspaces ({workspaces.length})</div>
            <WorkspaceList
              workspaces={visibleWorkspaces}
              activeWorkspace={activeWorkspace}
              loadingWorkspaces={loadingWorkspaces}
              workspaceError={workspaceError}
              onSelectWorkspace={onSelectWorkspace}
              onRequestDeleteWorkspace={onRequestDeleteWorkspace}
              onRetryLoad={onRetryLoad}
            />
          </div>

          <form
            onSubmit={onQuickCreateWorkspace}
            style={{
              marginTop: "auto",
              display: "flex",
              flexDirection: "column",
              gap: "6px",
            }}
          >
            <div className="section-label">Quick Create</div>
            <div className="flex gap-2">
              <input
                type="text"
                aria-label="New workspace name"
                maxLength={100}
                placeholder="Workspace name..."
                value={newWorkspaceName}
                disabled={creatingWorkspace}
                onChange={(e) => onNewWorkspaceNameChange(e.target.value)}
                style={{
                  flex: 1,
                  background: "rgba(255,255,255,0.03)",
                  border: "1px solid var(--border-subtle)",
                  borderRadius: "var(--radius-sm)",
                  padding: "6px 10px",
                  fontSize: "0.82rem",
                  color: "#fff",
                  outline: "none",
                }}
              />
              <button
                type="submit"
                className="btn btn-secondary"
                style={{ padding: "6px 10px" }}
                disabled={creatingWorkspace || !newWorkspaceName.trim()}
                title="Add workspace"
                aria-label="Create workspace"
              >
                <Plus size={14} />
              </button>
            </div>
          </form>
        </div>
      ) : (
        <div
          style={{
            padding: "16px 0",
            display: "flex",
            flexDirection: "column",
            alignItems: "center",
            gap: "14px",
          }}
        >
          {workspaces.map((ws) => (
            <button
              key={ws.id}
              type="button"
              className={`icon-btn ${activeWorkspace?.id === ws.id ? "text-cyan-400" : ""}`}
              onClick={() => onSelectWorkspace(ws)}
              title={ws.name}
              aria-label={`Select workspace ${ws.name}`}
              style={{
                background:
                  activeWorkspace?.id === ws.id ? "rgba(0,210,255,0.12)" : "transparent",
              }}
            >
              <Compass size={18} />
            </button>
          ))}
        </div>
      )}
    </aside>
  );
};

export default Sidebar;
