/**
 * Trials / Search — every candidate the programme has tried.
 *
 * The single source is the C1 registry (`data/registry.sqlite`), read STRICTLY read-only: the
 * service snapshots it into its own temporary directory and opens the copy with `mode=ro`, so
 * nothing this panel renders can write to the registry, not even SQLite's own sidecar bookkeeping.
 *
 * What the panel shows per candidate, and where each thing comes from:
 *
 *  - the **state** from `trial_attempt.outcome`, BESIDE the state derived from the event log. The
 *    two are written by different code paths, so a disagreement is surfaced rather than resolved;
 *  - the **family** and the **parent ids** from `hypothesis.row_json`;
 *  - the **DSL source** from `trial_specification.row_json.canonical_dsl` — rendered, never
 *    evaluated, with its identity checked against the attempt's own `canonical_hash`;
 *  - the **selection history** from `retry_of`, `reuses_evaluation_of` and the event log.
 */
import { AbsentBlock, ConsoleHead, Field, Fields, LifecycleChain, NotStated, SourceLine, StateChip } from "../components/ConsoleStates";
import { PanelShell, Section } from "../components/Panel";
import { LIVE_POLL_MS } from "../console/config";
import type { Candidate, TrialsPayload } from "../console/types";
import { useConsole } from "../console/useConsole";
import { DslSource } from "../dsl/DslSource";
import { formatInteger } from "../format/numbers";

export function TrialsPanel() {
  const trials = useConsole<TrialsPayload>("/trials", { pollMs: LIVE_POLL_MS });
  const payload = trials.data;

  return (
    <PanelShell
      title="Trials — every candidate the search has tried"
      contract="Reads the C1 registry at data/registry.sqlite, opened strictly read-only. Each candidate shows the state the registry records, the DSL source it was compiled from (rendered, never executed), and its parentage."
    >
      <ConsoleHead
        endpoint="/console/trials"
        asOfUtc={payload?.as_of_utc ?? null}
        loading={trials.loading}
        error={trials.error}
        pollMs={LIVE_POLL_MS}
        onRefresh={trials.refresh}
      />

      {trials.endpointMissing ? (
        <p className="state state--error">
          <strong>The console service does not answer this endpoint.</strong> The service may predate this panel, or
          <code>VITE_CONSOLE_BASE</code> may point at something else.
        </p>
      ) : null}

      {payload !== null && !payload.available ? (
        <AbsentBlock
          headline={payload.reason === "absent" ? "The registry does not exist at this path" : "The registry could not be read"}
          lines={[
            payload.source === undefined ? "No registry was opened." : "",
            payload.error ?? "",
            "The console reads the registry through a snapshot: it copies the database into its own temporary directory and opens the COPY with mode=ro, so reading it can never create the -shm or -wal files that a WAL-mode database would otherwise need beside the live file.",
            "Point it elsewhere with --registry <path>, or run the service with --repo-root <checkout>.",
            payload.reason === "absent"
              ? "No candidates are shown because no registry was found — this is not a registry with zero candidates."
              : "",
          ]}
        />
      ) : null}

      {payload?.available ? (
        <>
          <SourceLine label="the registry" source={payload.source ?? null} />

          {payload.schema !== undefined && payload.schema.missing_tables.length > 0 ? (
            <p className="state state--error">
              <strong>The schema is not the one this panel expects.</strong> Missing: {payload.schema.missing_tables.join(", ")}.
              The columns that depend on them are shown as not stated.
            </p>
          ) : null}

          {payload.warnings !== undefined && payload.warnings.length > 0 ? (
            <ul className="list">
              {payload.warnings.map((warning) => (
                <li key={warning}>
                  <span className="chip chip--warn">warning</span> {warning}
                </li>
              ))}
            </ul>
          ) : null}

          {payload.tallies !== undefined ? (
            <Section title="What is in the registry" note={payload.tallies.label}>
              <div className="tallies">
                <span className="tally">
                  <span className="tally__value">{formatInteger(payload.tallies.candidates)}</span>
                  <span className="tally__label">candidates rendered</span>
                </span>
                <span className="tally">
                  <span className="tally__value">{formatInteger(payload.tallies.total_attempts_in_registry)}</span>
                  <span className="tally__label">attempts in the registry</span>
                </span>
                {Object.entries(payload.tallies.by_state)
                  .filter(([, count]) => count > 0)
                  .map(([state, count]) => (
                    <span className="tally" key={state}>
                      <span className="tally__value">{formatInteger(count)}</span>
                      <span className="tally__label">
                        <StateChip state={state} />
                      </span>
                    </span>
                  ))}
              </div>
              {payload.tallies.truncated ? (
                <p className="state state--none">
                  This response carries the most recent {formatInteger(payload.tallies.limit)} attempts. The registry holds{" "}
                  {formatInteger(payload.tallies.total_attempts_in_registry)} — older ones are not shown.
                </p>
              ) : null}
            </Section>
          ) : null}

          {payload.candidates !== undefined && payload.candidates.length === 0 ? (
            <AbsentBlock
              headline="The registry holds no candidates"
              lines={[
                "The database exists and has the expected tables, and trial_attempt is empty.",
                "Nothing has been recorded through the C1 attempt API yet — an empty search, not a failed read.",
              ]}
            />
          ) : null}

          {payload.candidates?.map((candidate) => (
            <CandidateCard
              key={candidate.attempt_id}
              candidate={candidate}
              chain={payload.lifecycle?.chain_stages ?? null}
            />
          ))}

          {payload.lifecycle !== undefined ? (
            <Section title="The lifecycle the registry enforces">
              <p className="section__note">
                The twelve states and the twelve transitions are the registry&rsquo;s own closed vocabulary
                (<code>TRIAL_STATES</code> / <code>TRIAL_TRANSITIONS</code>), transcribed so the chain above is drawn
                from the machine that enforces it. Terminal states have no outgoing edge:{" "}
                {payload.lifecycle.terminal.join(", ")}.
              </p>
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th scope="col">from</th>
                      <th scope="col">to</th>
                    </tr>
                  </thead>
                  <tbody>
                    {payload.lifecycle.transitions.map(([from, to]) => (
                      <tr key={`${from}->${to}`}>
                        <td>
                          <StateChip state={from} />
                        </td>
                        <td>
                          <StateChip state={to} />
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </Section>
          ) : null}

          {payload.holdout_receipts !== undefined ? (
            <Section
              title="Holdout access receipt"
              note="The sealed boundary writes each holdout read as a row here, not as a file. The Phase 0C holdout is never read (PD51), so an empty list is the expected state."
            >
              {payload.holdout_receipts.length === 0 ? (
                <p className="state state--none">The registry records no holdout access.</p>
              ) : (
                <div className="table-wrap">
                  <table className="table">
                    <thead>
                      <tr>
                        <th scope="col">#</th>
                        <th scope="col">access id</th>
                        <th scope="col">holdout</th>
                        <th scope="col">freeze</th>
                        <th scope="col">requested</th>
                      </tr>
                    </thead>
                    <tbody>
                      {payload.holdout_receipts.map((receipt) => (
                        <tr key={receipt.access_id}>
                          <td>{receipt.access_index}</td>
                          <td>
                            <code>{receipt.access_id}</code>
                          </td>
                          <td>
                            <code>{receipt.holdout_id}</code>
                          </td>
                          <td>
                            <code>{receipt.freeze_id}</code>
                          </td>
                          <td>{receipt.requested_at}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </Section>
          ) : null}
        </>
      ) : null}
    </PanelShell>
  );
}

function CandidateCard({ candidate, chain }: { candidate: Candidate; chain: string[][] | null }) {
  const stateAgrees = candidate.derived_state === null || candidate.derived_state === candidate.state;
  return (
    <section className="candidate">
      <header className="candidate__head">
        <div>
          <code className="candidate__id">{candidate.attempt_id}</code>
          <span className="candidate__family">
            {candidate.family === null ? <NotStated what="a family" /> : <strong>{candidate.family}</strong>}
          </span>
        </div>
        <div className="candidate__state">
          <StateChip state={candidate.state} />
          <span className="candidate__position">
            {candidate.chain_position === null ? "position not stated" : `stage ${candidate.chain_position}`}
          </span>
        </div>
      </header>

      {!stateAgrees ? (
        <p className="state state--mismatch">
          <strong>The two state records disagree.</strong> The attempt row says <code>{candidate.state}</code>; the last
          event says <code>{candidate.derived_state}</code>. They are written by different code paths, so the console
          shows both rather than choosing.
        </p>
      ) : null}

      {chain !== null && candidate.chain_position !== null ? (
        <LifecycleChain stages={chain} position={candidate.chain_position} state={candidate.state} />
      ) : null}

      <Fields>
        <Field label="Campaign">
          <code>{candidate.campaign_id}</code>
        </Field>
        <Field label="Trial">
          {candidate.trial_id === null ? <NotStated what="a trial id" /> : <code>{candidate.trial_id}</code>}
        </Field>
        <Field label="Recorded (UTC)">{candidate.created_at_utc}</Field>
        <Field label="State, as recorded" title={candidate.state_source}>
          <StateChip state={candidate.state} /> <span className="kv__note"> from {candidate.state_source}</span>
        </Field>
        <Field label="State, as derived">
          {candidate.derived_state === null ? (
            <NotStated what="an event for this attempt" />
          ) : (
            <>
              <StateChip state={candidate.derived_state} />
              <span className="kv__note"> from {candidate.derived_state_source}</span>
            </>
          )}
        </Field>
        <Field label="Return vector produced">
          <span className={`chip chip--${candidate.return_vector ? "pass" : "none"}`}>
            {candidate.return_vector ? "yes" : "no"}
          </span>
        </Field>
        <Field label="Evaluation reused">
          {candidate.evaluation_reused ? (
            <>
              <span className="chip chip--warn">yes</span> from <code>{candidate.reuses_evaluation_of}</code>
            </>
          ) : (
            <span className="chip chip--none">no — this attempt was evaluated</span>
          )}
        </Field>
        <Field label="Parent ids">
          {candidate.parent_ids === null ? (
            <NotStated what="parent ids" reason={candidate.null_reasons?.parent_ids} />
          ) : candidate.parent_ids.length === 0 ? (
            <>an empty list — this attempt declares no parent</>
          ) : (
            candidate.parent_ids.map((parent) => (
              <code className="candidate__link" key={parent}>
                {parent}
              </code>
            ))
          )}
        </Field>
        <Field label="Retry of">
          {candidate.retry_of === null ? (
            <>none — this is not a retry</>
          ) : (
            <>
              <code>{candidate.retry_of}</code>
              <span className="kv__note"> predecessor state {candidate.predecessor_state}</span>
            </>
          )}
        </Field>
        <Field label="Canonical hash">
          {candidate.canonical_hash === null ? (
            <NotStated what="a canonical hash" reason={candidate.canonical_hash_reason_code} />
          ) : (
            <code>{candidate.canonical_hash}</code>
          )}
        </Field>
        <Field label="Cost of the attempt">
          {candidate.cost === null || candidate.cost === undefined ? (
            <NotStated what="a cost" reason={candidate.prompt_hash === null ? "no_llm_in_0c" : null} />
          ) : (
            <code>{JSON.stringify(candidate.cost)}</code>
          )}
        </Field>
        <Field label="Provenance">
          <span className="kv__note">
            proposer {candidate.proposer_policy_version ?? "not stated"} · seed{" "}
            {candidate.proposer_seed === undefined ? "not stated" : String(candidate.proposer_seed)} · compiler{" "}
            {candidate.compiler_version ?? "not stated"}
          </span>
        </Field>
      </Fields>

      {candidate.gate_values !== null && candidate.gate_values.length > 0 ? (
        <div className="candidate__gates">
          <h4 className="job__subhead">Gate values recorded for this candidate</h4>
          <ul className="list">
            {candidate.gate_values.map((gate) => (
              <li key={gate.gate}>
                <code>{gate.gate}</code> — <span className="chip chip--none">{gate.verdict}</span>
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {candidate.rejection_reasons !== null && candidate.rejection_reasons.length > 0 ? (
        <div className="candidate__gates">
          <h4 className="job__subhead">Rejection reasons the record states</h4>
          <ul className="list">
            {candidate.rejection_reasons.map((reason) => (
              <li key={`${reason.code}-${reason.source}`}>
                <code>{reason.code}</code> <span className="kv__note">from {reason.source}</span>
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {candidate.canonical_dsl === null ? (
        <AbsentBlock
          headline="No DSL source is recorded"
          lines={[
            "The trial_specification row carries no canonical_dsl for this attempt.",
            candidate.canonical_hash_reason_code !== null
              ? `The registry gives the reason: ${candidate.canonical_hash_reason_code}.`
              : "",
            "A candidate that never compiled has no canonical source, so none is shown.",
          ]}
        />
      ) : (
        <DslSource
          text={candidate.canonical_dsl}
          expectedHash={candidate.canonical_hash}
          hashReason={candidate.canonical_hash_reason_code}
        />
      )}

      {candidate.state_transitions.length > 0 ? (
        <details className="dsl__more">
          <summary>Event history ({candidate.state_transitions.length})</summary>
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th scope="col">event</th>
                  <th scope="col">from</th>
                  <th scope="col">to</th>
                  <th scope="col">at (UTC)</th>
                </tr>
              </thead>
              <tbody>
                {candidate.state_transitions.map((transition) => (
                  <tr key={transition.event_id}>
                    <td>{transition.event_id}</td>
                    <td>{transition.from_state === null ? <em>initial</em> : <StateChip state={transition.from_state} />}</td>
                    <td>
                      <StateChip state={transition.to_state} />
                    </td>
                    <td>{transition.created_at_utc}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
      ) : null}
    </section>
  );
}
