/**
 * The dashboard shell.
 *
 * Every panel is fetched lazily: only the selected panel is mounted, so opening the app
 * against a checkout that carries a 24 MiB PB5 report costs nothing until that panel is
 * opened. The selected panel lives in the URL hash so a view can be linked and reloaded.
 */
import { useEffect, useState } from "react";
import { ARTIFACT_BASE } from "./artifacts/config";
import { artifactIndex } from "./artifacts/index";
import { ProgrammePanel } from "./panels/ProgrammePanel";
import { GateAPanel } from "./panels/GateAPanel";
import { Wp12Panel } from "./panels/Wp12Panel";
import { EquityPanel } from "./panels/EquityPanel";
import { Pb2Panel } from "./panels/Pb2Panel";
import { Pb5Panel } from "./panels/Pb5Panel";
import { GateBPanel, GateCPanel } from "./panels/GatesPanel";

interface PanelDefinition {
  id: string;
  label: string;
  render: () => React.ReactNode;
}

const PANELS: PanelDefinition[] = [
  { id: "programme", label: "Programme", render: () => <ProgrammePanel /> },
  { id: "gate_a", label: "Gate A", render: () => <GateAPanel /> },
  { id: "wp12", label: "WP12 reconciliation", render: () => <Wp12Panel /> },
  { id: "equity", label: "Equity reports", render: () => <EquityPanel /> },
  { id: "pb2", label: "Crypto universe", render: () => <Pb2Panel /> },
  { id: "pb5", label: "PB5 baselines", render: () => <Pb5Panel /> },
  { id: "gate_b", label: "Gate B", render: () => <GateBPanel /> },
  { id: "gate_c", label: "Gate C", render: () => <GateCPanel /> },
];

const DEFAULT_PANEL = "programme";

function useHashPanel(): [string, (id: string) => void] {
  const [panel, setPanel] = useState(() => panelFromHash());
  useEffect(() => {
    const onHashChange = () => setPanel(panelFromHash());
    window.addEventListener("hashchange", onHashChange);
    return () => window.removeEventListener("hashchange", onHashChange);
  }, []);
  const select = (id: string) => {
    window.location.hash = `#/${id}`;
    setPanel(id);
  };
  return [panel, select];
}

function panelFromHash(): string {
  const raw = window.location.hash.replace(/^#\/?/, "");
  return PANELS.some((panel) => panel.id === raw) ? raw : DEFAULT_PANEL;
}

export function App() {
  const [selected, select] = useHashPanel();
  const active = PANELS.find((panel) => panel.id === selected) ?? PANELS[0];
  const produced = Object.values(artifactIndex.artifacts).filter((entry) => entry.present).length;
  const total = Object.keys(artifactIndex.artifacts).length;

  return (
    <div className="app">
      <a className="skip" href="#main">
        Skip to content
      </a>

      <header className="topbar">
        <div className="topbar__brand">
          <span className="topbar__mark" aria-hidden="true" />
          <div>
            <h1 className="topbar__title">AIQuant</h1>
            <p className="topbar__subtitle">
              Read-only view over the programme's committed artifacts
            </p>
          </div>
        </div>
        <dl className="topbar__facts">
          <div>
            <dt>Artifacts present</dt>
            <dd>
              {produced}
              <span className="tile__of"> / {total}</span>
            </dd>
          </div>
          <div>
            <dt>Artifact base</dt>
            <dd>
              <code>{ARTIFACT_BASE === "" ? "(same origin)" : ARTIFACT_BASE}</code>
            </dd>
          </div>
          <div>
            <dt>Index generated</dt>
            <dd>
              <code>{artifactIndex.generatedAtUtc}</code>
            </dd>
          </div>
        </dl>
      </header>

      <nav className="nav" aria-label="Panels">
        {PANELS.map((panel) => (
          <button
            type="button"
            key={panel.id}
            className={`nav__item${panel.id === selected ? " nav__item--active" : ""}`}
            aria-current={panel.id === selected ? "page" : undefined}
            onClick={() => select(panel.id)}
          >
            {panel.label}
          </button>
        ))}
      </nav>

      <main className="main" id="main">
        {active === undefined ? null : active.render()}
      </main>

      <footer className="footer">
        <p>
          Every panel cites the artifact it renders and the SHA-256 of the bytes it received. This UI invents no number and
          recalculates no statistic (PD61): where an artifact is absent it says so, and where it publishes only a digest
          it shows the digest rather than a value.
        </p>
        <p className="footer__meta">
          Read-only: the only network requests are GETs for artifacts under <code>{ARTIFACT_BASE || "/"}</code>. No
          analytics, no CDN, no credentials.
        </p>
      </footer>
    </div>
  );
}
