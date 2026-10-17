/**
 * The console shell.
 *
 * v2 turns the v1 artifact dashboard into an OPERATIONS CONSOLE, so the navigation is ordered by the
 * question a viewer arrives with, not by the order the artifacts were produced:
 *
 *  1. **Activity** and **Trials** come first — "what is the programme doing now, and what has it
 *     tried" is the console's purpose, and those are the two panels that answer it;
 *  2. **Search overview** follows under its own **Search** heading - the whole search at a glance,
 *     with the service's totals, averages, funnel and per-campaign rows;
 *  3. **Findings**, **Campaigns** and the **P2 chain** campaign browser follow - "what has it
 *     found, and what did it cost";
 *  4. the v1 artifact panels (Programme, Gates A/B/C, WP12, Equity, Universe, Baselines) keep their
 *     digest badges and move behind their own heading.
 *
 * Every panel is still mounted lazily: only the selected one renders, so opening the console costs
 * nothing until a panel is chosen. The console panels poll only where the question is live
 * (Activity, Trials), and the artifact panels still verify the bytes they receive.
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
  /** The heading this panel sits under in the navigation. */
  group: string;
  render: () => React.ReactNode;
}

/** The console's own panels come first; this is the order the programme's questions are asked in. */
const PANELS: PanelDefinition[] = [
  { id: "activity", label: "Activity", group: "Now", render: () => <ActivityPanel /> },
  { id: "trials", label: "Trials", group: "Now", render: () => <TrialsPanel /> },
  // The whole search at a glance sits between the two live panels and the outcome records: its
  // totals and averages are the context in which the campaign browser below is read.
  { id: "search_overview", label: "Search overview", group: "Search", render: () => <SearchOverviewPanel /> },
  { id: "findings", label: "Findings", group: "Outcomes", render: () => <FindingsPanel /> },
  { id: "campaigns", label: "Campaigns", group: "Outcomes", render: () => <CampaignsPanel /> },
  // The P2 chain is a record of the discovery runs. It stays under **Outcomes** because it is the
  // same kind of artifact as the C6 records beside it; it is now a campaign browser, polled live
  // while a campaign runs. Its id is unchanged.
  { id: "p2chain", label: "P2 chain", group: "Outcomes", render: () => <P2ChainPanel /> },
  // The paper run is a record of a finished benchmark, not a live feed: it sits with the chain
  // records under Outcomes. It is the PNL view the user ordered (PD62); it reads
  // reports/paper/paper_run.json and derives no statistic.
  { id: "pnl", label: "Paper PNL", group: "Outcomes", render: () => <PnlPanel /> },
  { id: "programme", label: "Programme", group: "Artifacts", render: () => <ProgrammePanel /> },
  { id: "gate_a", label: "Gate A", group: "Artifacts", render: () => <GateAPanel /> },
  { id: "wp12", label: "WP12 reconciliation", group: "Artifacts", render: () => <Wp12Panel /> },
  { id: "equity", label: "Equity reports", group: "Artifacts", render: () => <EquityPanel /> },
  { id: "pb2", label: "Crypto universe", group: "Artifacts", render: () => <Pb2Panel /> },
  { id: "pb5", label: "PB5 baselines", group: "Artifacts", render: () => <Pb5Panel /> },
  { id: "gate_b", label: "Gate B", group: "Artifacts", render: () => <GateBPanel /> },
  { id: "gate_c", label: "Gate C", group: "Artifacts", render: () => <GateCPanel /> },
];

const GROUPS = [...new Set(PANELS.map((panel) => panel.group))];

/** The console's purpose comes first: Activity, then Trials. */
const DEFAULT_PANEL = "activity";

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
        {GROUPS.map((group) => (
          <div className="nav__group" key={group}>
            <span className="nav__label">{group}</span>
            {PANELS.filter((panel) => panel.group === group).map((panel) => (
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
          </div>
        ))}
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
