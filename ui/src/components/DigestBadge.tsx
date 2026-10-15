/**
 * The per-artifact digest badge (PD61: every panel cites the artifact + digest it renders).
 *
 * Four states, and the difference between them matters:
 *   verified   — the bytes on screen hash to the digest the index recorded
 *   mismatch   — they do not; the artifact on disk has moved since the index was generated,
 *                or something rewrote it in transit. The panel still renders the body, loudly
 *                flagged.
 *   unavailable— nothing was served (no bytes to hash)
 *   unindexed  — bytes arrived but no digest was ever recorded for this path, so nothing can
 *                be claimed. This is NOT "verified".
 */
import { abbreviateDigest } from "../format/numbers";
import type { DigestVerdict } from "../artifacts/verify";

const LABELS: Record<DigestVerdict["status"], string> = {
  verified: "digest verified",
  mismatch: "DIGEST MISMATCH",
  unavailable: "digest unavailable",
  unindexed: "not indexed",
};

const EXPLANATIONS: Record<DigestVerdict["status"], string> = {
  verified: "SHA-256 of the bytes served matches the generated index.",
  mismatch: "SHA-256 of the bytes served does NOT match the generated index. Re-run `npm run index` if the artifact was legitimately regenerated.",
  unavailable: "No bytes were served, so there is nothing to hash.",
  unindexed: "The file was served but the index has no digest for it. Run `npm run index` to record one.",
};

export function DigestBadge({ verdict, digest }: { verdict: DigestVerdict; digest: string | null }) {
  const shown = digest ?? verdict.expected ?? verdict.actual;
  return (
    <span className="digest-badge" title={EXPLANATIONS[verdict.status]}>
      <span className={`digest-status digest-status--${verdict.status}`}>{LABELS[verdict.status]}</span>
      <code className="digest-hex" title={shown ?? undefined}>
        {shown === null ? "—" : abbreviateDigest(shown)}
      </code>
    </span>
  );
}
