import { useEffect, useState } from "react";
import { AgentConsole } from "./components/AgentConsole";
import { Board } from "./components/Board";
import { SettingsSheet } from "./components/SettingsSheet";
import { Sidebar } from "./components/Sidebar";
import { ToastLayer } from "./components/ui";
import { actions, useStore } from "./lib/store";
import { connect, disconnect } from "./lib/ws";
import { Home } from "./views/Home";
import { Settings } from "./views/Settings";

/**
 * One shell: conversation rail, the active surface (chat or Models), the optional
 * activity column, and the two global overlays (scheduled work, settings).
 *
 * Keeping the rail and overlays here means every view gets the same navigation and
 * nothing is a dead button: the Scheduled board opens from Models too.
 */
export default function App() {
  const state = useStore();
  const [sheetOpen, setSheetOpen] = useState(false);
  const [boardOpen, setBoardOpen] = useState(false);
  const [consoleOpen, setConsoleOpen] = useState(false);
  const [navOpen, setNavOpen] = useState(false);

  useEffect(() => {
    try {
      if (!localStorage.getItem("arc.lang")) localStorage.setItem("arc.lang", "fa");
    } catch {
      /* storage may be unavailable */
    }
    void actions.init();
    connect();
    return () => disconnect();
  }, []);

  useEffect(() => {
    document.documentElement.dir = state.lang === "fa" ? "rtl" : "ltr";
    document.documentElement.lang = state.lang;
  }, [state.lang]);

  return (
    <>
      <div className={`app${navOpen ? " nav-open" : ""}`}>
        <Sidebar
          onOpenBoard={() => setBoardOpen(true)}
          onOpenSettings={() => setSheetOpen(true)}
          onNavigate={() => setNavOpen(false)}
          onClose={() => setNavOpen(false)}
        />
        {navOpen && <div className="nav-scrim" onClick={() => setNavOpen(false)} aria-hidden="true" />}

        <main className="main">
          {state.view === "settings" ? (
            <Settings onOpenSettings={() => setSheetOpen(true)} />
          ) : (
            <Home
              onOpenNav={() => setNavOpen(true)}
              onOpenSettings={() => setSheetOpen(true)}
              onOpenBoard={() => setBoardOpen(true)}
              consoleOpen={consoleOpen}
              onToggleConsole={() => setConsoleOpen((value) => !value)}
            />
          )}
        </main>

        <AgentConsole open={consoleOpen} onClose={() => setConsoleOpen(false)} />
      </div>

      <Board open={boardOpen} onClose={() => setBoardOpen(false)} />
      {sheetOpen && <SettingsSheet onClose={() => setSheetOpen(false)} />}
      <ToastLayer />
    </>
  );
}
