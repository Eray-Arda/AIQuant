/**
 * Furniture shared by the console's four panels.
 *
 * The rules v1 established hold here unchanged, and these components exist so no panel can forget
 * them:
 *
 *  - an unavailable source renders an HONEST state with its reason, never a zero and never a
 *    placeholder that could be mistaken for data;
 *  - a number always shows where it came from — `SourceLine` is the console's equivalent of v1's
 *    digest badge;
 *  - state is carried by a LABEL as well as a colour, so nothing depends on hue alone.
 *
 * One console-specific judgement is encoded here: `not_running` is NEUTRAL, not an error. A job
 * that has finished is the normal end of a job; painting it red would cry wolf and train a viewer
 * to ignore the colour that matters.
 */
import type { ReactNode } from "react";
import type { ChainCampaignStatus, SourceRef } from "../console/types";
import { formatBytes } from "../format/numbers";

/** The provenance line: which file the panel's numbers came from, and which bytes. */
export function SourceLine({ label, source, extra }: { label: string; source: SourceRef | null; extra?: ReactNode }) {
  if (source === null) {
    return (
      <div className="console-source">
        <span className="chip chip--none">no source</span>
        <span className="console-source__note">{label} records no readable source</span>
      </div>
    );
  }
  return (
    <div className="console-source">
      <code className="console-source__path" title={source.path}>
        {source.path}
      </code>
      <span className="chip chip--exact" title={`the SHA-256 of the bytes the service read: ${source.sha256}`}>
        sha256 {source.sha256.slice(0, 12)}…
      </span>
      <span className="console-source__note">
        {formatBytes(source.bytes)} · written {source.mtime_utc}
      </span>
      {extra}
    </div>
  );
}

/** The console's honest empty state: a headline, the reason, and where the data would come from. */
export function AbsentBlock({ headline, lines }: { headline: string; lines: (string | null)[] }) {
  const shown = lines.filter((line): line is string => line !== null && line.length > 0);
  return (
    <div className="empty">
      <p className="empty__headline">{headline}</p>
      {shown.map((line) => (
        <p className="empty__body" key={line}>
          {line}
        </p>
      ))}
    </div>
  );
}

/** The header of a live panel: when the view was taken, and how to retake it. */
export function ConsoleHead({
  endpoint,
  asOfUtc,
  loading,
  error,
  pollMs,
  onRefresh,
}: {
  endpoint: string;
  asOfUtc: string | null;
  loading: boolean;
  error: string | null;
  pollMs: number;
  onRefresh: () => void;
}) {
  return (
    <div className="console-head">
      <div className="console-head__facts">
        <code className="console-source__path">{endpoint}</code>
        <span className={`chip ${pollMs > 0 ? "chip--pass" : "chip--none"}`}>
          {pollMs > 0 ? `live · re-read every ${Math.round(pollMs / 1000)} s` : "read once"}
        </span>
        {asOfUtc !== null ? <span className="console-source__note">as of {asOfUtc}</span> : null}
      </div>
      <button type="button" className="button" onClick={onRefresh} disabled={loading}>
        {loading ? "Reading…" : "Refresh"}
      </button>
    </div>
  );
}

/** The liveness verdict, as a labelled chip plus the basis the service gave for it. */
export function VerdictChip({ verdict }: { verdict: string }) {
  const tone = TONES[verdict] ?? "none";
  const label = LABELS[verdict] ?? verdict;
  return <span className={`chip chip--${tone}`}>{label}</span>;
}

/**
 * The tone of each verdict.
 *
 * `not_running` is deliberately neutral rather than a failure tone: a job that has exited is the
 * normal end of a job. `running_stalled` and `running_unconfirmed` are warnings — the process
 * exists, but the console cannot corroborate progress and must not imply that it can.
 */
const TONES: Record<string, string> = {
  running: "pass",
  running_stalled: "warn",
  running_unconfirmed: "warn",
  not_running: "none",
  unknown: "none",
  error: "fail",
};

const LABELS: Record<string, string> = {
  running: "running",
  running_stalled: "running · no output",
  running_unconfirmed: "running · unconfirmed",
  not_running: "not running",
  unknown: "cannot be established",
  error: "liveness error",
};

/** The tone of a lifecycle state, from the state's own meaning. */
export function stateTone(state: string): string {
  if (state === "frozen_for_validation" || state === "frozen_for_holdout" || state === "final_decision") return "pass";
  if (state === "rejected" || state === "invalid" || state === "failed") return "fail";
  if (state === "duplicate") return "none";
  if (state === "running") return "warn";
  return "none";
}

export function StateChip({ state }: { state: string }) {
  return <span className={`chip chip--${stateTone(state)}`}>{state}</span>;
}

/**
 * The lifecycle chain: the eight display stages, with the candidate's position marked.
 *
 * The ordering is the registry's own (`TRIAL_CHAIN_STAGES` / `TRIAL_FIRST_POSITION`), passed in by
 * the caller — the console never invents a sequence of its own. `rejected` legitimately appears in
 * two stages; the position shown is the state's FIRST one, which is the registry's own rule.
 */
export function LifecycleChain({
  stages,
  position,
  state,
}: {
  stages: string[][];
  position: number | null;
  state: string;
}) {
  return (
    <ol className="chain" aria-label={`lifecycle position ${position ?? "unknown"} of ${stages.length - 1}`}>
      {stages.map((stage, index) => {
        const current = position === index;
        const passed = position !== null && index < position;
        return (
          <li
            key={stage.join("|")}
            className={`chain__step${current ? " chain__step--current" : ""}${passed ? " chain__step--passed" : ""}`}
            aria-current={current ? "step" : undefined}
          >
            <span className="chain__index">{index}</span>
            <span className="chain__states">{stage.join(" / ")}</span>
            {current ? <span className="chip chip--none">the candidate is here: {state}</span> : null}
          </li>
        );
      })}
    </ol>
  );
}

/** A campaign status plus the panel's conservative "no status stated" fallback. */
export type CampaignDisplayStatus = ChainCampaignStatus | "not_written";

/** The service's campaign status as a labelled chip; state never depends on colour alone. */
export function CampaignStatusChip({ status, title }: { status: CampaignDisplayStatus; title?: string | null }) {
  const tone = CAMPAIGN_STATUS_TONES[status];
  return (
    <span className={`chip chip--${tone}`} title={title ?? undefined}>
      {CAMPAIGN_STATUS_LABELS[status]}
    </span>
  );
}

const CAMPAIGN_STATUS_LABELS: Record<CampaignDisplayStatus, string> = {
  recorded: "recorded",
  in_progress: "running",
  record_absent: "record absent",
  no_world: "no world",
  record_unparseable: "record unparseable",
  record_refused: "record refused",
  record_not_a_file: "record not a file",
  not_written: "record not written",
};

const CAMPAIGN_STATUS_TONES: Record<CampaignDisplayStatus, string> = {
  recorded: "pass",
  in_progress: "warn",
  record_absent: "none",
  no_world: "none",
  record_unparseable: "fail",
  record_refused: "fail",
  record_not_a_file: "fail",
  not_written: "none",
};

/** A record field the source does not state. Never a zero, never an empty string. */
export function NotStated({ what, reason }: { what: string; reason?: string | null }) {
  return (
    <span className="not-stated" title={reason ?? undefined}>
      the record states no {what}
      {reason ? ` (${reason})` : ""}
    </span>
  );
}

/** A key/value row, matching v1's `.kv` furniture. */
export function Field({ label, children, title }: { label: string; children: ReactNode; title?: string }) {
  return (
    <div className="kv" title={title}>
      <dt className="kv__key">{label}</dt>
      <dd className="kv__value">{children}</dd>
    </div>
  );
}

export function Fields({ children }: { children: ReactNode }) {
  return <dl className="kv-list">{children}</dl>;
}

/** `yes`/`no` for a recorded boolean, with an explicit dash when the record does not state one. */
export function RecordedBoolean({ value, yes = "yes", no = "no" }: { value: boolean | null; yes?: string; no?: string }) {
  if (value === null) return <NotStated what="this flag" />;
  return <>{value ? yes : no}</>;
}
