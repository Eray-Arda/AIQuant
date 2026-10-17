/**
 * The console shell, minimized.
 *
 * The user's directive is that the console shows the essentials first and keeps everything else one
 * click away. There are exactly two top-level groups:
 *
 *  1. **Search** - the essentials, always visible: **Overview** (the whole search at a glance) and
 *     **Campaigns** (the discovery-chain campaign browser, id `p2chain`);
 *  2. **More** - every other panel, COLLAPSED by default: Activity, Trials, Findings, the C6
 *     records, Paper PNL, and the eight artifact panels. One click opens the group; the active
 *     panel is revealed if it is reached through the URL hash.
 *
 * The default panel is **Overview**. A viewer therefore lands on the search totals, clicks
 * Campaigns to browse, and reaches everything else through More.
 *
 * Every panel is still mounted lazily: only the selected one renders. The live panels keep their
 * existing polls, and the artifact panels still verify the bytes they receive.
 */
import { useEffect, useState } from "react";
import { ARTIFACT_BASE } from "./artifacts/config";
import { artifactIndex } from "./artifacts/index";
import { CONSOLE_BASE } from "./console/config";
import { ActivityPanel } from "./panels/ActivityPanel";
import { CampaignsPanel } from "./panels/CampaignsPanel";
import { P2ChainPanel } from "./panels/P2ChainPanel";
import { PnlPanel } from "./panels/PnlPanel";
import { SearchOverviewPanel } from "./panels/SearchOverviewPanel";
import { FindingsPanel } from "./panels/FindingsPanel";
import { TrialsPanel } from "./panels/TrialsPanel";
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
  /** The top-level navigation group. There are exactly two. */
  group: "Search" | "More";
  /** A small in-group label in More; "Artifacts" separates the read-only v1 panels. */
  section?: "Artifacts";
  render: () => React.ReactNode;
}

/** The essentials first; everything else lives in the collapsed More group. */
const PANELS: PanelDefinition[] = [
  { id: "search_overview", label: "Overview", group: "Search", render: () => <SearchOverviewPanel /> },
  // The discovery-chain browser keeps its id; its label is the user-facing "Campaigns".
  { id: "p2chain", label: "Campaigns", group: "Search", render: () => <P2ChainPanel /> },

  { id: "activity", label: "Activity", group: "More", render: () => <ActivityPanel /> },
  { id: "trials", label: "Trials", group: "More", render: () => <TrialsPanel /> },
  { id: "findings", label: "Findings", group: "More", render: () => <FindingsPanel /> },
  // The C6 campaign records keep their id; the label distinguishes them from the Search
  // campaign browser (the P2 discovery chain).
  { id: "campaigns", label: "C6 records", group: "More", render: () => <CampaignsPanel /> },
  { id: "pnl", label: "Paper PNL", group: "More", render: () => <PnlPanel /> },
  { id: "programme", label: "Programme", group: "More", section: "Artifacts", render: () => <ProgrammePanel /> },
  { id: "gate_a", label: "Gate A", group: "More", section: "Artifacts", render: () => <GateAPanel /> },
  { id: "wp12", label: "WP12 reconciliation", group: "More", section: "Artifacts", render: () => <Wp12Panel /> },
  { id: "equity", label: "Equity reports", group: "More", section: "Artifacts", render: () => <EquityPanel /> },
  { id: "pb2", label: "Crypto universe", group: "More", section: "Artifacts", render: () => <Pb2Panel /> },
  { id: "pb5", label: "PB5 baselines", group: "More", section: "Artifacts", render: () => <Pb5Panel /> },
  { id: "gate_b", label: "Gate B", group: "More", section: "Artifacts", render: () => <GateBPanel /> },
  { id: "gate_c", label: "Gate C", group: "More", section: "Artifacts", render: () => <GateCPanel /> },
];

const SEARCH_PANELS = PANELS.filter((panel) => panel.group === "Search");
const MORE_PANELS = PANELS.filter((panel) => panel.group === "More");
const MORE_CONSOLE_PANELS = MORE_PANELS.filter((panel) => panel.section === undefined);
const MORE_ARTIFACT_PANELS = MORE_PANELS.filter((panel) => panel.section === "Artifacts");

const MORE_PANELS_ID = "more-panels";

/** The viewer lands on the search overview. */
const DEFAULT_PANEL = "search_overview";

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
  const [moreOpen, setMoreOpen] = useState(
    () => PANELS.find((panel) => panel.id === selected)?.group === "More",
  );
  const active = PANELS.find((panel) => panel.id === selected) ?? PANELS[0];
  const produced = Object.values(artifactIndex.artifacts).filter((entry) => entry.present).length;
  const total = Object.keys(artifactIndex.artifacts).length;

  // A panel reached through the URL hash must not be hidden behind a collapsed group.
  useEffect(() => {
    if (PANELS.find((panel) => panel.id === selected)?.group === "More") setMoreOpen(true);
  }, [selected]);

  const navItem = (panel: PanelDefinition) => (
    <button
      type="button"
      key={panel.id}
      className={`nav__item${panel.id === selected ? " nav__item--active" : ""}`}
      aria-current={panel.id === selected ? "page" : undefined}
      onClick={() => select(panel.id)}
    >
      {panel.label}
    </button>
  );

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
              Operations console — read-only over the programme&rsquo;s live state and committed artifacts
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
            <dt>Console API</dt>
            <dd>
              <code>{CONSOLE_BASE === "" ? "(same origin)" : CONSOLE_BASE}</code>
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
        <div className="nav__group">
          <span className="nav__label">Search</span>
          {SEARCH_PANELS.map(navItem)}
        </div>
        <div className="nav__group nav__group--more">
          <button
            type="button"
            className="nav__more-toggle"
            aria-expanded={moreOpen}
            aria-controls={MORE_PANELS_ID}
            onClick={() => setMoreOpen((open) => !open)}
          >
            <span className="nav__label">More</span>
            <span className="nav__more-marker" aria-hidden="true">
              {moreOpen ? "-" : "+"}
            </span>
          </button>
          {moreOpen ? (
            <div className="nav__more-items" id={MORE_PANELS_ID}>
              {MORE_CONSOLE_PANELS.map(navItem)}
              <span className="nav__sublabel">Artifacts</span>
              {MORE_ARTIFACT_PANELS.map(navItem)}
            </div>
          ) : null}
        </div>
      </nav>

      <main className="main" id="main">
        {active === undefined ? null : active.render()}
      </main>

      <footer className="footer">
        <p>
          Every panel cites the artifact, registry row or process fact it renders. The console invents no number and
          recalculates no statistic (PD61): where a source is absent it says why, and where a record states only a digest
          it shows the digest rather than a value.
        </p>
        <p className="footer__meta">
          Read-only: the service answers <code>GET</code> and <code>HEAD</code> only, never executes a shell, opens the
          registry with <code>mode=ro</code> on a copy in its own temporary directory, and binds{" "}
          <code>127.0.0.1</code>. No analytics, no CDN, no credentials.
        </p>
      </footer>
    </div>
  );
}
