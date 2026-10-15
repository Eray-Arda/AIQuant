/**
 * The encoded-number renderer.
 *
 * The backend publishes every exact rational as one of four things, and they are NOT
 * interchangeable:
 *
 *   1. a bare string — either a plain integer ("1000000") or exact fraction text ("125/4")
 *   2. `{decimal, decimal_is_exact, fraction}` — short exact text, published inline
 *   3. `{decimal, decimal_is_exact, fraction_chars, fraction_sha256}` — long exact text,
 *      published only as its length and digest
 *   4. `{fraction_sha256}` alone — no numeric value exists to show
 *
 * Case 3's `decimal_is_exact: false` means the decimal is a ROUNDED READING, not the value.
 * The whole point of this component is to never let that distinction disappear: every
 * approximation is flagged, and every digest-only value is refused rather than guessed.
 */
import { isDigestOnly, isEncodedNumber, isFractionText } from "../artifacts/types";
import { formatPercent, toDisplayString } from "../format/numbers";

export interface EncodedValueProps {
  value: unknown;
  /** Also show a percentage reading (only ever for a plain decimal). */
  percent?: boolean;
  /** Show the exact fraction text inline rather than only on hover. */
  showExactText?: boolean;
}

export function EncodedValue({ value, percent = false, showExactText = false }: EncodedValueProps) {
  if (value === null || value === undefined) {
    return <span className="value value--absent" title="The artifact states no value here.">—</span>;
  }

  if (isDigestOnly(value)) {
    return (
      <span className="value value--digest-only" title="The exact text exceeds the publishing threshold; only its digest is published.">
        <span className="chip chip--warn">digest only</span>
        <code className="value__text">{shortDigest(value.fraction_sha256)}</code>
        <span className="value__note">exact value not published</span>
      </span>
    );
  }

  if (isEncodedNumber(value)) {
    const exact = value.decimal_is_exact;
    return (
      <span className="value">
        <code className="value__text" title={exact ? "Exact." : "Rounded reading — not the exact value."}>
          {value.decimal}
        </code>
        {exact ? (
          <span className="chip chip--exact" title="The decimal expansion terminates; this decimal IS the value.">
            exact
          </span>
        ) : (
          <span
            className="chip chip--approx"
            title="The expansion does not terminate. This is a rounded significant-digit reading, not the exact value."
          >
            ≈{value.decimal_significant_digits ?? 15} s.f.
          </span>
        )}
        {percent ? <PercentNote decimal={value.decimal} /> : null}
        {value.fraction !== undefined ? (
          <FullText label="exact fraction" text={value.fraction} inline={showExactText} />
        ) : null}
        {value.fraction_sha256 !== undefined ? (
          <span
            className="value__note"
            title={`SHA-256 of the exact value's text (${value.fraction_chars ?? "?"} characters).`}
          >
            exact text {value.fraction_chars !== undefined ? `${value.fraction_chars} chars` : ""}{" "}
            <code>{shortDigest(value.fraction_sha256)}</code>
          </span>
        ) : null}
        {value.exact_square !== undefined ? (
          <FullText label="exact square" text={value.exact_square} inline={showExactText} />
        ) : null}
      </span>
    );
  }

  const text = toDisplayString(value as string | number | null);
  if (text === null) {
    return <span className="value value--unrenderable">unrenderable</span>;
  }
  return (
    <span className="value">
      <code className="value__text">{text}</code>
      {isFractionText(text) ? (
        <span className="chip chip--exact" title="An exact rational published as fraction text.">
          exact fraction
        </span>
      ) : null}
      {percent ? <PercentNote decimal={text} /> : null}
    </span>
  );
}

function PercentNote({ decimal }: { decimal: string }) {
  const rendered = formatPercent(decimal);
  if (rendered === null) return null;
  return (
    <span className="value__note" title="A percentage rendering of the decimal above — no new quantity is computed.">
      {rendered}
    </span>
  );
}

function FullText({ label, text, inline }: { label: string; text: string; inline: boolean }) {
  if (inline) {
    return (
      <span className="value__note">
        <span className="value__label">{label}</span> <code>{text}</code>
      </span>
    );
  }
  return (
    <details className="value__details">
      <summary>{label}</summary>
      <code className="value__full">{text}</code>
    </details>
  );
}

export function shortDigest(digest: string): string {
  return digest.length <= 20 ? digest : `${digest.slice(0, 12)}…${digest.slice(-6)}`;
}
