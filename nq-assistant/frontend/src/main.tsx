import "@fontsource-variable/atkinson-hyperlegible-next";
import { StrictMode, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { useOnline, useView } from "./api";
import { Header } from "./header";
import { Journal } from "./journal";
import { LivePage } from "./live";
import { Results } from "./results";
import { SettingsPage } from "./settings";
import "./style.css";

const PAGES = { live: "Live", journal: "Journal", results: "Backtests", settings: "Settings" } as const;
type Page = keyof typeof PAGES;
const fromHash = (): Page => (location.hash.slice(1) in PAGES ? location.hash.slice(1) as Page : "live");

function App() {
  const [page, setPage] = useState(fromHash);
  const v = useView(), online = useOnline();
  useEffect(() => {
    const f = () => setPage(fromHash());
    addEventListener("hashchange", f);
    return () => removeEventListener("hashchange", f);
  }, []);
  const sig = v?.setup?.state === "signaled" && v.setup.signal ? v.setup : null;
  document.title = !online ? "Not connected | NQ Assistant"
    : sig ? `Potential ${sig.direction} | NQ Assistant` : "NQ Assistant";
  return (
    <>
      <Header />
      <nav aria-label="Pages">
        {Object.entries(PAGES).map(([k, label]) => (
          <a key={k} href={`#${k}`} aria-current={k === page ? "page" : undefined}>{label}</a>
        ))}
        {v?.simulated && <p className="sim">{v.mode === "replay"
          ? "Replay of recorded prices. Nothing here is happening now."
          : "Simulation. These prices are invented."}</p>}
      </nav>
      {!online && <p className="banner bad" role="alert">The dashboard lost contact with the app. If this stays, start NQ Assistant from the desktop shortcut.</p>}
      <main className={page}>
        {page === "live" ? <LivePage /> : page === "journal" ? <Journal /> : page === "results" ? <Results /> : <SettingsPage />}
      </main>
    </>
  );
}
createRoot(document.getElementById("root")!).render(<StrictMode><App /></StrictMode>);
