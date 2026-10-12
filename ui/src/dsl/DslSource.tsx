/**
 * `DslSource` — a candidate's C2 DSL source, rendered for a human.
 *
 * Three guarantees, each of which the component's own tests assert:
 *
 *  1. **The characters on screen are the characters stored.** Tokens become `<span>`s, and the
 *     whitespace BETWEEN them is emitted verbatim from the source. Nothing is reflowed, re-spaced
 *     or re-ordered in the primary view.
 *  2. **It is never evaluated.** Rendering is a `map` over tokens into spans. There is no `eval`,
 *     no `new Function`, no dynamic property lookup and no interpreter of any kind — the tokens are
 *     strings the component only ever displays.
 *  3. **Identity is checked, not asserted.** When the record carries a `canonical_hash`, the
 *     component hashes the text it is about to display and compares. A mismatch is shown loudly,
 *     because a source whose digest does not match is not the source the record is about.
 *
 * A second, clearly-labelled rendering shows the same tokens with canonical spacing (CR6). It is
 * cosmetic and says so: canonical form is already one-key-per-line, so the two agree on any real
 * canonical record — which is exactly why showing both is safe.
 */
import { useEffect, useState } from "react";
import { sha256Hex } from "../artifacts/verify";
import { BLOCK_KEYS, canonicalValues, tokenizeSource, type Token, type TokenRole } from "./tokenize";

export interface DslSourceProps {
  /** The stored source text. Shown exactly. */
  text: string;
  /** The digest the record states for this source, when it states one (`trial_attempt.canonical_hash`). */
  expectedHash?: string | null;
  /** What the text is, for the heading: `canonical_dsl`, `original_proposal`, … */
  label?: string;
  /** The reason the record gives when it states no hash. */
  hashReason?: string | null;
}

export function DslSource({ text, expectedHash = null, label = "canonical_dsl", hashReason = null }: DslSourceProps) {
  const parsed = tokenizeSource(text);
  const identity = useIdentity(text, expectedHash);

  return (
    <div className="dsl">
      <div className="dsl__head">
        <span className="dsl__label">{label}</span>
        <span className="chip chip--none">
          {parsed.fragment ? "fragment (one expression, no block keys)" : `${parsed.lines.length} block line(s)`}
        </span>
        <IdentityBadge identity={identity} expectedHash={expectedHash} hashReason={hashReason} />
      </div>

      {parsed.problems.length > 0 ? (
        <ul className="dsl__problems">
          {parsed.problems.map((problem) => (
            <li key={problem}>
              <span className="chip chip--fail">not compilable</span> {problem}
            </li>
          ))}
        </ul>
      ) : null}

      <pre className="dsl__code" aria-label={`${label} source`}>
        {parsed.lines.map((line, index) => (
          // Lines are positional renderings of the stored text; the text is the identity.
          // eslint-disable-next-line react/no-array-index-key
          <div className="dsl__line" key={index}>
            {line.key !== null ? (
              <>
                <span
                  className={`tok tok--${line.unknownKey ? "unknown_block_key" : "block_key"}`}
                  title={line.keyKind === null ? "not one of the closed seven block keys" : `${line.keyKind} line`}
                >
                  {line.key}
                </span>
                <span className="tok tok--punctuation">:</span>{" "}
              </>
            ) : null}
            {renderExact(line.value, line.tokens)}
          </div>
        ))}
      </pre>

      <details className="dsl__more">
        <summary>Tokens ({parsed.tokens.length})</summary>
        <p className="dsl__note">
          The stored text split into tokens by the console&rsquo;s own tokenizer, which mirrors the frozen grammar&rsquo;s
          punctuation set, identifier rules, number rules and <code>d</code> window suffix. Token text is shown verbatim.
        </p>
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th scope="col">#</th>
                <th scope="col">kind</th>
                <th scope="col">role</th>
                <th scope="col">text</th>
              </tr>
            </thead>
            <tbody>
              {parsed.tokens.map((token, index) => (
                // eslint-disable-next-line react/no-array-index-key
                <tr key={index}>
                  <td>{index}</td>
                  <td>{token.kind}</td>
                  <td>
                    <span className={`tok tok--${token.role}`}>{token.role}</span>
                  </td>
                  <td>
                    <code>{token.text}</code>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>

      <details className="dsl__more">
        <summary>Canonically spaced (cosmetic)</summary>
        <p className="dsl__note">
          The same tokens joined with the CR6 spacing rules: <code>name(arg, arg)</code>,{" "}
          <code>days=30d</code> unspaced, operators with a single space, and the boolean operators in their functional
          form. This is a READING AID — the stored bytes above are the source of truth, and the digest is over those.
        </p>
        <pre className="dsl__code dsl__code--spaced">
          {canonicalValues(text).map((line) => (line.key === null ? line.spaced : `${line.key}: ${line.spaced}`)).join("\n")}
        </pre>
      </details>

      <TokenLegend />
    </div>
  );
}

/**
 * Emit the value EXACTLY as stored, with each token wrapped.
 *
 * The gaps between tokens are sliced back out of the original string, so a run of spaces, a tab or
 * a newline survives untouched. This is the function that makes guarantee (1) true.
 */
function renderExact(value: string, tokens: Token[]) {
  const parts: React.ReactNode[] = [];
  let cursor = 0;
  tokens.forEach((token, index) => {
    if (token.start > cursor) {
      // Plain whitespace, kept verbatim so the rendering is character-for-character.
      // eslint-disable-next-line react/no-array-index-key
      parts.push(<span key={`gap-${index}`}>{value.slice(cursor, token.start)}</span>);
    }
    parts.push(
      <span className={`tok tok--${token.role}`} key={`tok-${index}`} title={ROLE_TITLES[token.role]}>
        {token.text}
      </span>,
    );
    cursor = token.end;
  });
  if (cursor < value.length) parts.push(<span key="tail">{value.slice(cursor)}</span>);
  return <>{parts}</>;
}

type Identity =
  | { status: "unavailable" }
  | { status: "pending" }
  | { status: "verified"; digest: string }
  | { status: "mismatch"; digest: string; expected: string };

/**
 * Hash the displayed text and compare it with the digest the record states.
 *
 * This is a check of the RECORD's own claim about this text, not a recomputation of any statistic:
 * `canonical_hash` is defined as the SHA-256 of the canonical text (CR9), so the comparison is
 * exactly the record's own definition, applied to the bytes on screen.
 */
function useIdentity(text: string, expectedHash: string | null): Identity {
  const [identity, setIdentity] = useState<Identity>({ status: "unavailable" });

  useEffect(() => {
    if (expectedHash === null || expectedHash.length === 0) {
      setIdentity({ status: "unavailable" });
      return;
    }
    let live = true;
    setIdentity({ status: "pending" });
    const encoded = new TextEncoder().encode(text);
    sha256Hex(encoded.buffer as ArrayBuffer)
      .then((digest) => {
        if (!live) return;
        // CR9 carries a `sha256:` prefix in some places and a bare hex digest in the registry
        // column; normalise both before comparing.
        const expected = expectedHash.replace(/^sha256:/, "").toLowerCase();
        setIdentity(
          digest.toLowerCase() === expected
            ? { status: "verified", digest }
            : { status: "mismatch", digest, expected },
        );
      })
      .catch(() => {
        if (live) setIdentity({ status: "unavailable" });
      });
    return () => {
      live = false;
    };
  }, [text, expectedHash]);

  return identity;
}

function IdentityBadge({
  identity,
  expectedHash,
  hashReason,
}: {
  identity: Identity;
  expectedHash: string | null;
  hashReason: string | null;
}) {
  if (expectedHash === null || expectedHash.length === 0) {
    return (
      <span className="chip chip--none" title="the record states no canonical hash for this attempt">
        no digest recorded{hashReason !== null ? ` · ${hashReason}` : ""}
      </span>
    );
  }
  if (identity.status === "pending") return <span className="chip chip--none">checking identity…</span>;
  if (identity.status === "verified") {
    return (
      <span className="chip chip--exact" title={`sha256 of the text shown: ${identity.digest}`}>
        identity verified · sha256 {identity.digest.slice(0, 12)}…
      </span>
    );
  }
  if (identity.status === "mismatch") {
    return (
      <span className="chip chip--fail" title={`shown: ${identity.digest} · recorded: ${identity.expected}`}>
        identity MISMATCH
      </span>
    );
  }
  return <span className="chip chip--none">identity not checkable here</span>;
}

const ROLE_TITLES: Record<TokenRole, string> = {
  block_key: "one of the closed seven block keys",
  unknown_block_key: "not one of the closed seven block keys — the compiler refuses this",
  operator: "a frozen operator (a call)",
  alias: "an alias; the compiler resolves it before canonicalisation",
  boolean: "a boolean operator — uppercase only",
  keyword: "a named-argument keyword",
  field: "a declared market-data field",
  field_windowed: "a declared field that must be written in call form with days=",
  parameter: "a declared tunable parameter symbol (a bare name that is not a field, operator or keyword)",
  number: "a numeric literal",
  string: "a string literal — the grammar has no production for one, so this cannot compile",
  operator_symbol: "an infix operator symbol",
  punctuation: "punctuation",
  refused_surface: "a name the grammar recognises AND refuses (an unrestricted-code surface)",
  unexpected: "a character the grammar has no production for",
  invalid: "malformed",
};

/** The colour key, so a reader never has to guess what a colour means. */
function TokenLegend() {
  const rows: [TokenRole, string][] = [
    ["block_key", "block key"],
    ["operator", "frozen operator"],
    ["field", "market-data field"],
    ["field_windowed", "windowed field"],
    ["parameter", "tunable parameter"],
    ["number", "literal"],
    ["boolean", "AND / OR / NOT"],
    ["keyword", "argument keyword"],
    ["refused_surface", "refused surface"],
    ["unexpected", "unexpected"],
  ];
  return (
    <div className="dsl__legend">
      <span className="dsl__legend-title">Token roles (the closed block keys: {BLOCK_KEYS.join(", ")})</span>
      {rows.map(([role, label]) => (
        <span className="dsl__legend-item" key={role}>
          <span className={`tok tok--${role}`}>{label}</span>
        </span>
      ))}
    </div>
  );
}
