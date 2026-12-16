import { useEffect } from "react";
import { ToastLayer } from "./components/ui";
import { actions, useStore } from "./lib/store";
import { connect, disconnect } from "./lib/ws";
import { Home } from "./views/Home";

/**
 * One surface, one conversation.
 *
 * The twelve instrument panels that used to live here were removed from the product
 * on request: ease of use beats surface area. Their source is retained under
 * `src/views/` but nothing imports them, so they are not part of the build.
 */
export default function App() {
  const state = useStore();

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

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        document.querySelector<HTMLTextAreaElement>(".input-shell textarea")?.focus();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  return (
    <>
      <Home />
      <ToastLayer />
    </>
  );
}