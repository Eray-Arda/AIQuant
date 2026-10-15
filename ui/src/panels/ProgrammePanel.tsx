/**
 * Panel 1 — Programme.
 *
 * The phase/gate status is derived from ARTIFACT PRESENCE, and from nothing else. There is no
 * stored status to drift out of date: a gate is "produced" exactly when its record is in the
 * generated index, and "not produced yet" otherwise. Nothing here reads a byte of artifact
 * content, so this panel costs nothing to open — it renders the index itself.
 *
 * The digests shown here are the ones the index recorded. Each panel re-verifies the bytes it
 * actually fetches; this table is the map, not the verification.
 */
import { artifactIndex } from "../artifacts/index";
import { formatBytes } from "../format/numbers";
import { PanelShell, Section } from "../components/Panel";

interface GateRow {
  id: string;
  order: string;
  gate: string;
  question: string;
  artifacts: string[];
}

/** The programme's own order (docs/status.md §1). */
const GATES: GateRow[] = [
  {
    id: "phase0a",
    order: "1",
    gate: "0A — equity validation",
    question: "Can the implementation reconstruct known equity signals?",
    artifacts: ["wp12_packet", "gate_a_record"],
  },
  {
    id: "phase0b",
    order: "2",
    gate: "0B — crypto mechanics",
    question: "Does the engine account correctly for the target crypto market?",
    artifacts: ["pb2_universe", "pb5_baselines", "pb5_baseline_freeze"],
  },
  {
    id: "phase0c",
    order: "3",
    gate: "0C — reject noise",
    question: "Does the entire search process reject false discoveries?",
    artifacts: ["c0b_partition_lock", "c0b_merne", "gate_c_record"],
  },
  {
    id: "phase0b_gateb",
    order: "2b",
    gate: "0B — Gate B record",
    question: "The market-data and mechanics gate that closes Phase 0B.",
    artifacts: ["gate_b_record"],
  },
];

export function ProgrammePanel() {
  const produced = Object.values(artifactIndex.artifacts).filter((entry) => entry.present).length;
  const total = Object.keys(artifactIndex.artifacts).length;

  return (
    <PanelShell
      title="Programme"
      contract="Where the programme stands, derived from which artifacts exist in this checkout. Status is read from artifact presence alone — no gate state is stored in the UI."
    >
      <Section
        title="Index"
        note={
          <>
            Generated {artifactIndex.generatedAtUtc} by <code>{artifactIndex.generator}</code>. {produced} of {total} declared
            artifacts are present in this checkout. An absent artifact is a legitimate state: the producing job has not run, or its
            branch has not been merged.
          </>
        }
      >
        <div className="tiles">
          <div className="tile">
            <div className="tile__label">Artifacts present</div>
            <div className="tile__value">
              {produced}
              <span className="tile__of"> / {total}</span>
            </div>
          </div>
        </div>
      </Section>

      {GATES.map((row) => (
        <Section title={`${row.order}. ${row.gate}`} key={row.id} note={row.question}>
          <table className="table">
            <thead>
              <tr>
                <th scope="col">Artifact</th>
                <th scope="col">State</th>
                <th scope="col">Digest recorded at index time</th>
                <th scope="col">Size</th>
              </tr>
            </thead>
            <tbody>
              {row.artifacts.map((id) => {
                const entry = artifactIndex.artifacts[id];
                if (entry === undefined) {
                  return (
                    <tr key={id}>
                      <td>
                        <code>{id}</code>
                      </td>
                      <td>
                        <span className="chip chip--warn">not in the index</span>
                      </td>
                      <td>—</td>
                      <td>—</td>
                    </tr>
                  );
                }
                return (
                  <tr key={id}>
                    <td>
                      <code className="artifact__path">{entry.path}</code>
                      <div className="tile__note">{entry.label}</div>
                    </td>
                    <td>
                      {entry.present ? (
                        <span className="chip chip--pass">produced</span>
                      ) : (
                        <span className="chip chip--none">not produced yet</span>
                      )}
                    </td>
                    <td>
                      <code title={entry.sha256 ?? undefined}>{entry.sha256 ?? "—"}</code>
                    </td>
                    <td>{entry.present ? formatBytes(entry.bytes) : "—"}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </Section>
      ))}

      <Section
        title="Every declared artifact"
        note="The full manifest, so nothing the dashboard can read is hidden from this page."
      >
        <table className="table">
          <thead>
            <tr>
              <th scope="col">Id</th>
              <th scope="col">Path</th>
              <th scope="col">Panel</th>
              <th scope="col">State</th>
            </tr>
          </thead>
          <tbody>
            {Object.entries(artifactIndex.artifacts)
              .sort(([a], [b]) => a.localeCompare(b))
              .map(([id, entry]) => (
                <tr key={id}>
                  <td>
                    <code>{id}</code>
                  </td>
                  <td>
                    <code className="artifact__path">{entry.path}</code>
                  </td>
                  <td>{entry.panel}</td>
                  <td>
                    {entry.present ? (
                      <span className="chip chip--pass">produced</span>
                    ) : (
                      <span className="chip chip--none">not produced yet</span>
                    )}
                  </td>
                </tr>
              ))}
          </tbody>
        </table>
      </Section>
    </PanelShell>
  );
}
