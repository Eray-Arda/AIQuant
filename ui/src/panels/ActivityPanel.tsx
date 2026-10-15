/**
 * Activity / Now — what the programme is doing at this moment.
 *
 * This panel is the console's answer to "what is the program doing now", so it is the one view that
 * POLLS. Two consequences follow, and both are visible on screen:
 *
 *  - the header states when the view was taken (`as_of_utc`), because a live view that does not say
 *    when it looked is a snapshot pretending otherwise;
 *  - liveness is never inferred from a fresh log file. The service decides from the PID and uses
 *    the log only to corroborate, so the panel renders the verdict AND the basis the service gave
 *    for it. "running · unconfirmed" is a real, common state: the process is alive and the console
 *    has not yet seen the log change twice.
 *
 * A job that has exited shows "not running" in a NEUTRAL chip, not an error tone — finishing is the
 * normal end of a job.
 */
import { AbsentBlock, ConsoleHead, Field, Fields, NotStated, SourceLine, VerdictChip } from "../components/ConsoleStates";
import { PanelShell, Section } from "../components/Panel";
import { LIVE_POLL_MS } from "../console/config";
import type { ActivityPayload, JobStatus } from "../console/types";
import { useConsole } from "../console/useConsole";
import { formatBytes, formatInteger } from "../format/numbers";

export function ActivityPanel() {
  const activity = useConsole<ActivityPayload>("/activity", { pollMs: LIVE_POLL_MS });
  const payload = activity.data;

  return (
    <PanelShell
      title="Activity — what is running now"
      contract="Reads the jobs manifest at data/runs/jobs.json. A job's liveness is decided by its process id; the log only ever corroborates, so a stop that left a recent log file behind is still reported as stopped."
    >
      <ConsoleHead
        endpoint="/console/activity"
        asOfUtc={payload?.as_of_utc ?? null}
        loading={activity.loading}
        error={activity.error}
        pollMs={LIVE_POLL_MS}
        onRefresh={activity.refresh}
      />

      {activity.error !== null && payload !== null ? (
        <p className="state state--error">
          <strong>The most recent read failed.</strong> {activity.error} The view below is the last one that succeeded.
        </p>
      ) : null}

      {activity.loading && payload === null ? <p className="state state--loading">Reading the jobs manifest…</p> : null}

      {/*
        The service failing is its own state, and it must never look like "no jobs": a blank panel
        would be indistinguishable from a programme with nothing running.
      */}
      {!activity.loading && payload === null ? (
        <AbsentBlock
          headline={activity.endpointMissing ? "The console service does not answer this endpoint" : "The console service could not be read"}
          lines={[
            activity.endpointMissing
              ? "The service may predate this panel, or VITE_CONSOLE_BASE may point at something else. Run `npm run console` or use `npm run dev`, which mounts the data layer on the same origin."
              : "",
            activity.error ?? "",
            "No job is shown because the console could not ask — this is not a programme with nothing running.",
          ]}
        />
      ) : null}

      {payload !== null && payload.error !== null ? (
        <p className="state state--error">
          <strong>The manifest could not be read.</strong> {payload.error}
        </p>
      ) : null}

      {payload !== null && !payload.recorded ? (
        <AbsentBlock
          headline="No jobs recorded"
          lines={[
            `There is no jobs manifest at ${payload.manifest.path}.`,
            "This is the clean state: nothing has been launched through the console's convention, so the panel shows no job rather than an empty one.",
            "A launcher writes the manifest: an object with \"schema_version\": 1 and a \"jobs\" array. Each job states id, label, phase, command, started_at_utc, log_path, artifacts and either a pid or a pid_file. Paths outside the repository use the tmp: prefix or an absolute path, and are only readable under the repository or a temporary directory.",
            payload.reason ?? "",
          ]}
        />
      ) : null}

      {payload !== null && payload.recorded && payload.jobs.length === 0 ? (
        <AbsentBlock
          headline="The manifest records no jobs"
          lines={[
            `${payload.manifest.path} exists and carries an empty "jobs" array.`,
            "No job is shown because none was recorded — this is not a job that failed to load.",
          ]}
        />
      ) : null}

      {payload !== null && payload.invalid_entries.length > 0 ? (
        <Section title="Manifest entries the console could not use">
          <p className="section__note">
            One malformed entry does not hide the rest of the manifest, so these are reported beside the jobs that did
            load.
          </p>
          <ul className="list">
            {payload.invalid_entries.map((entry) => (
              <li key={entry}>
                <span className="chip chip--fail">invalid entry</span> {entry}
              </li>
            ))}
          </ul>
        </Section>
      ) : null}

      {payload?.jobs.map((job) => (
        <JobCard key={job.id} job={job} />
      ))}

      {payload !== null ? (
        <Section title="How liveness is decided">
          <p className="section__note">{payload.liveness_note}</p>
          <p className="section__note">
            The tail is at most {formatBytes(payload.tail_bytes)} of each log, and the byte range actually returned is
            printed beside it — a truncated head is stated, never silently dropped.
          </p>
        </Section>
      ) : null}
    </PanelShell>
  );
}

function JobCard({ job }: { job: JobStatus }) {
  return (
    <section className="job">
      <header className="job__head">
        <div>
          <h3 className="job__label">{job.label}</h3>
          <code className="job__id">{job.id}</code>
        </div>
        <div className="job__verdict">
          <VerdictChip verdict={job.verdict} />
          <span className="job__phase">phase {job.phase}</span>
        </div>
      </header>

      <p className="job__basis">{job.verdict_basis}</p>

      <Fields>
        <Field label="Command" title={job.command}>
          <code>{job.command}</code>
        </Field>
        <Field label="Started (UTC)">{job.started_at_utc}</Field>
        <Field label="Elapsed since start">
          {job.elapsed_seconds === null ? (
            <NotStated what="a usable start time" reason={job.elapsed_note} />
          ) : (
            <>
              {formatDuration(job.elapsed_seconds)}
              {job.verdict === "not_running" ? <span className="kv__note"> — the process has exited, so this is how long ago it started, not how long it ran</span> : null}
            </>
          )}
        </Field>
        <Field label="Process id">
          {job.pid === null ? (
            <NotStated what="a pid or pid_file" />
          ) : (
            <>
              <code>{job.pid}</code>{" "}
              <span className={`chip chip--${job.pid_alive === true ? "pass" : job.pid_alive === false ? "none" : "warn"}`}>
                {job.pid_alive === true ? "exists" : job.pid_alive === false ? "does not exist" : "unknown"}
              </span>
              {job.pid_source !== null ? <span className="kv__note"> from {job.pid_source}</span> : null}
            </>
          )}
        </Field>
        <Field label="Last log write">
          {job.log.present !== true || job.log.seconds_since_last_write === null ? (
            <NotStated what="a readable log" reason={job.log.error} />
          ) : (
            <>
              {formatDuration(job.log.seconds_since_last_write)} ago
              {job.log.mtime_utc !== null ? <span className="kv__note"> · {job.log.mtime_utc}</span> : null}
            </>
          )}
        </Field>
        <Field label="Log advancing">
          {job.log_advancing === null ? (
            <>
              <span className="chip chip--none">not yet observed twice</span>
              <span className="kv__note"> — answering this needs two reads, so the console does not claim it yet</span>
            </>
          ) : (
            <>
              <span className={`chip chip--${job.log_advancing ? "pass" : "warn"}`}>
                {job.log_advancing ? "yes" : "no"}
              </span>
              {job.observed_window_seconds !== null ? (
                <span className="kv__note"> over the last {formatDuration(job.observed_window_seconds)} of observation</span>
              ) : null}
            </>
          )}
        </Field>
        {job.expected_completion_utc !== null ? (
          <Field label="Expected completion (UTC)">{job.expected_completion_utc}</Field>
        ) : null}
      </Fields>

      {job.notes !== null ? <p className="job__notes">{job.notes}</p> : null}

      <div className="job__artifacts">
        <h4 className="job__subhead">Declared artifacts</h4>
        <ul className="list">
          {job.artifacts.map((artifact) => (
            <li key={artifact.path}>
              <span
                className={`chip chip--${artifact.state === "present" ? "pass" : artifact.state === "absent" ? "none" : "fail"}`}
              >
                {artifact.state}
              </span>{" "}
              <code>{artifact.path}</code>
              {artifact.state === "present" && artifact.bytes !== undefined ? (
                <span className="kv__note"> {formatBytes(artifact.bytes)} · {artifact.mtime_utc}</span>
              ) : null}
              {artifact.basis !== null && artifact.state !== "present" ? (
                <span className="kv__note"> {artifact.basis}</span>
              ) : null}
              {artifact.url !== undefined ? (
                <>
                  {" "}
                  <a className="link" href={artifact.url}>
                    open the bytes
                  </a>
                </>
              ) : null}
            </li>
          ))}
        </ul>
      </div>

      <LogTail job={job} />
    </section>
  );
}

function LogTail({ job }: { job: JobStatus }) {
  const range = job.log.byte_range;
  return (
    <div className="job__log">
      <h4 className="job__subhead">
        Log tail{" "}
        {range !== null ? (
          <span className="kv__note">
            bytes {formatInteger(range.start)}–{formatInteger(range.end)} of {formatInteger(range.total_bytes)}
            {job.log.truncated === true ? ` · truncated: the first ${formatInteger(range.start)} bytes are not shown` : " · the whole file"}
          </span>
        ) : null}
      </h4>
      <code className="job__log-path">{job.log.declared_path}</code>
      {job.log.present !== true ? (
        <p className="state state--none">
          The log could not be read{job.log.error !== null ? `: ${job.log.error}` : ""}. Nothing is shown rather than an
          empty tail that could be mistaken for silence.
        </p>
      ) : job.log.text === "" ? (
        <p className="state state--none">The log exists and is empty — nothing has been written to it yet.</p>
      ) : (
        <pre className="job__log-text">{job.log.text}</pre>
      )}
    </div>
  );
}

/** A duration in seconds as a compact human reading. Purely a formatter of the seconds reported. */
function formatDuration(seconds: number): string {
  if (seconds < 60) return `${seconds} s`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes} m ${String(seconds % 60).padStart(2, "0")} s`;
  const hours = Math.floor(minutes / 60);
  if (hours < 48) return `${hours} h ${String(minutes % 60).padStart(2, "0")} m`;
  return `${Math.floor(hours / 24)} d ${String(hours % 24).padStart(2, "0")} h`;
}
