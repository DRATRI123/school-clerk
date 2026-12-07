"use client";

import { createContext, useContext, useEffect, useState } from "react";

import { type Session, type Workspace, currentWorkspaceId, loadSession, setWorkspaceId } from "./api";

type Ctx = {
  ready: boolean;
  session: Session | null;
  workspace: Workspace | null;
  can: (perm: string) => boolean;
  switchWorkspace: (id: string) => void;
};

const SessionContext = createContext<Ctx>({
  ready: false,
  session: null,
  workspace: null,
  can: () => false,
  switchWorkspace: () => {},
});

export function SessionProvider({ children }: { children: React.ReactNode }) {
  const [ready, setReady] = useState(false);
  const [session, setSession] = useState<Session | null>(null);
  const [wsId, setWsId] = useState<string | null>(null);

  useEffect(() => {
    const sync = () => {
      const s = loadSession();
      setSession(s);
      let id = currentWorkspaceId();
      if (s && (!id || !s.workspaces.some((w) => w.workspace_id === id))) {
        id = s.workspaces[0]?.workspace_id ?? null;
        if (id) localStorage.setItem("scp.workspace", id);
      }
      setWsId(id);
      setReady(true);
    };
    sync();
    window.addEventListener("scp-session", sync);
    window.addEventListener("storage", sync);
    return () => {
      window.removeEventListener("scp-session", sync);
      window.removeEventListener("storage", sync);
    };
  }, []);

  const workspace = session?.workspaces.find((w) => w.workspace_id === wsId) ?? null;
  const perms = new Set(workspace?.permissions ?? []);
  return (
    <SessionContext.Provider
      value={{ ready, session, workspace, can: (p) => perms.has(p), switchWorkspace: setWorkspaceId }}
    >
      {children}
    </SessionContext.Provider>
  );
}

export const useSession = () => useContext(SessionContext);
