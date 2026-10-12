/**
 * Verdict and status chips.
 *
 * The tone is assigned from the verdict STRING the artifact carries — never from a threshold,
 * a comparison, or anything this UI decides. A verdict the map does not know renders with the
 * neutral `unknown` tone and its literal text intact, so a new verdict vocabulary shows up as
 * text rather than as a mis-coloured chip.
 */
import type { ReactNode } from "react";
import { asString } from "../artifacts/types";

type Tone = "pass" | "warn" | "fail" | "neutral" | "danger";

const TONES: Record<string, Tone> = {
  // Gate A / Gate B ledger
  satisfied: "pass",
  partially_satisfied_with_exception: "warn",
  not_satisfied: "fail",
  // Gate C
  pass: "pass",
  fail: "fail",
  missing: "fail",
  // Generic
  computed: "pass",
  withheld: "warn",
  withheld_by_design: "warn",
  complete: "pass",
  unavailable: "neutral",
  SUFFICIENT: "pass",
  LIMITED: "warn",
  APPROXIMATE: "warn",
  UNRESOLVED: "warn",
  TRADING: "pass",
  SETTLING: "neutral",
  active: "pass",
  suspended: "fail",
  // Gate A engine verdict
  PASS: "pass",
};

export function Verdict({ value, children }: { value: unknown; children?: ReactNode }) {
  const text = asString(value);
  if (text === null) {
    return <span className="chip chip--none">—</span>;
  }
  const tone: Tone = TONES[text] ?? "neutral";
  return (
    <span className={`chip chip--${tone}`} title={text}>
      {children ?? <span className="chip__literal">{text}</span>}
    </span>
  );
}

/**
 * The Gate A / Gate B sign-off marker. Its only job is to be impossible to mistake for a
 * signature. `CONTROLLER-SIGNOFF-REQUIRED` is rendered as the literal string the record
 * carries (the schema pins it as a const), next to an explicit "not signed" statement.
 */
export function SignOffStatus({
  signatureStatus,
  signedBy,
  signedOn,
}: {
  signatureStatus: string | null;
  signedBy: string | null;
  signedOn: string | null;
}) {
  if (signatureStatus === "SIGNED") {
    return (
      <span className="signoff signoff--signed">
        <span className="chip chip--pass">SIGNED</span>
        <span className="signoff__meta">
          {signedBy ?? "—"} · {signedOn ?? "—"}
        </span>
      </span>
    );
  }
  return (
    <span className="signoff signoff--required">
      <span className="chip chip--signoff" title="The schema pins this string as a const: the record is not signed.">
        {signatureStatus ?? "CONTROLLER-SIGNOFF-REQUIRED"}
      </span>
      <span className="signoff__meta">
        not signed · name {signedBy === null ? "null" : signedBy} · date {signedOn === null ? "null" : signedOn}
      </span>
    </span>
  );
}

export function Rule({ children }: { children: ReactNode }) {
  return <p className="rule">{children}</p>;
}
