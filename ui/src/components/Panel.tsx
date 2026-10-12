/**
 * Panel furniture: the shell, the per-artifact section, and the empty / mismatch states.
 *
 * Two robustness rules from the brief live here, so no panel can forget them:
 *
 *  - An absent artifact renders a clean, honest empty state. Never a zero, never a
 *    placeholder number, never a skeleton that looks like data. The gate has not been
 *    produced; the UI says exactly that, and says which file will appear.
 *  - A digest mismatch is VISIBLE. The body still renders (hiding it would conceal what
 *    actually arrived), under a banner that says the bytes do not match the index.
 */
import type { ReactNode } from "react";
import { useArtifact, type ArtifactResult } from "../artifacts/useArtifact";
import { formatBytes } from "../format/numbers";
import { DigestBadge } from "./DigestBadge";

export function PanelShell({
  title,
  contract,
  children,
}: {
  title: string;
  /** What this panel is, in one sentence — shown under the heading. */
  contract: string;
  children: ReactNode;
}) {
  return (
    <section className="panel">
      <header className="panel__head">
        <h2 className="panel__title">{title}</h2>
        <p className="panel__contract">{contract}</p>
      </header>
      {children}
    </section>
  );
}

export function Section({
  title,
  note,
  children,
}: {
  title: string;
  note?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section className="section">
      <h3 className="section__title">{title}</h3>
      {note !== undefined ? <p className="section__note">{note}</p> : null}
      {children}
    </section>
  );
}

/**
 * Renders one artifact: its source line (path + digest badge + size), then the body — or the
 * empty state when it has not been produced.
 */
export function ArtifactSection({
  id,
  title,
  hint,
  children,
}: {
  id: string;
  title?: string;
  /** Why this artifact may legitimately be missing, in the operator's words. */
  hint?: string;
  children: (artifact: ArtifactResult) => ReactNode;
}) {
  const artifact = useArtifact(id);
  const { entry } = artifact;

  return (
    <section className="artifact">
      <div className="artifact__source">
        {title !== undefined ? <h3 className="artifact__title">{title}</h3> : null}
        <div className="artifact__meta">
          <code className="artifact__path">{entry.path}</code>
          <DigestBadge verdict={artifact.digest} digest={artifact.digest.expected ?? artifact.digest.actual} />
          <span className="artifact__bytes">
            {artifact.loading ? "reading…" : artifact.byteLength !== null ? formatBytes(artifact.byteLength) : ""}
          </span>
        </div>
        {artifact.indexed ? null : (
          <p className="artifact__warn">
            This path is not in the generated index, so its digest cannot be verified. Run <code>npm run index</code>.
          </p>
        )}
      </div>

      {artifact.loading ? <p className="state state--loading">Reading {entry.path}…</p> : null}

      {!artifact.loading && !artifact.served && artifact.error === null ? (
        <EmptyState path={entry.path} hint={hint} />
      ) : null}

      {artifact.error !== null ? (
        <p className="state state--error">
          <strong>Could not read this artifact.</strong> {artifact.error}
        </p>
      ) : null}

      {artifact.digest.status === "mismatch" ? (
        <p className="state state--mismatch">
          <strong>Digest mismatch.</strong> The bytes served for <code>{entry.path}</code> hash to{" "}
          <code>{artifact.digest.actual}</code>, but the index records <code>{artifact.digest.expected}</code>. The
          content below is what was actually served — treat it as unverified.
        </p>
      ) : null}

      {artifact.served ? <div className="artifact__body">{children(artifact)}</div> : null}
    </section>
  );
}

/**
 * "Not produced yet." Deliberately contains no number at all — the honest state for an
 * artifact whose producing job has not run (or has not been merged) yet.
 */
export function EmptyState({ path, hint }: { path: string; hint?: string }) {
  return (
    <div className="empty">
      <p className="empty__headline">Not produced yet</p>
      <p className="empty__body">
        <code>{path}</code> was not served. This panel shows nothing rather than a placeholder or a zero.
      </p>
      {hint !== undefined ? <p className="empty__hint">{hint}</p> : null}
    </div>
  );
}

/** A labelled value row. `children` may be an `EncodedValue`, a string, or any node. */
export function KeyValue({ label, children, title }: { label: string; children: ReactNode; title?: string }) {
  return (
    <div className="kv" title={title}>
      <dt className="kv__key">{label}</dt>
      <dd className="kv__value">{children}</dd>
    </div>
  );
}

export function KeyValueList({ children }: { children: ReactNode }) {
  return <dl className="kv-list">{children}</dl>;
}

/** A small headline number tile. Never used to carry a value the artifact does not state. */
export function StatTile({ label, value, note }: { label: string; value: ReactNode; note?: ReactNode }) {
  return (
    <div className="tile">
      <div className="tile__label">{label}</div>
      <div className="tile__value">{value}</div>
      {note !== undefined ? <div className="tile__note">{note}</div> : null}
    </div>
  );
}

export function DataTable({
  columns,
  rows,
  caption,
}: {
  columns: string[];
  rows: ReactNode[][];
  caption?: string;
}) {
  if (rows.length === 0) {
    return <p className="state state--none">The artifact states no rows here.</p>;
  }
  return (
    <div className="table-wrap">
      <table className="table">
        {caption !== undefined ? <caption className="table__caption">{caption}</caption> : null}
        <thead>
          <tr>
            {columns.map((column) => (
              <th key={column} scope="col">
                {column}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, rowIndex) => (
            // Rows are positional renderings of a committed array; there is no stable id to key on.
            // eslint-disable-next-line react/no-array-index-key
            <tr key={rowIndex}>
              {row.map((cell, cellIndex) => (
                // eslint-disable-next-line react/no-array-index-key
                <td key={cellIndex}>{cell}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** Verbatim text (a `.md` companion, a rule statement, a long prose field). */
export function Verbatim({ text, label }: { text: string; label?: string }) {
  return (
    <div className="verbatim">
      {label !== undefined ? <div className="verbatim__label">{label}</div> : null}
      <pre className="verbatim__pre">{text}</pre>
    </div>
  );
}
