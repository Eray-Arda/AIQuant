/**
 * The C2 DSL: a PURE tokenizer and a faithful formatter for display.
 *
 * ## What this is, and what it will never be
 *
 * The C2 DSL is a frozen, closed language (`src/aiquant/search/dsl/grammar.py`). A candidate's
 * source is shown in the console so a human can read what the search tried — so this module does
 * two things and no more:
 *
 *  1. it **splits the text into tokens**, mirroring the frozen grammar's own tokenizer
 *     (the same punctuation set in the same longest-first order, the same identifier and number
 *     character rules, the same `d` window suffix, the same double-quoted-string rule);
 *  2. it **classifies each token** against the same closed vocabularies the compiler uses, and
 *     **formats** the source for the screen — one line per block key, monospace, coloured by role.
 *
 * It does NOT parse to a tree, does NOT type-check, does NOT canonicalise, and — the line that
 * matters — **never evaluates anything**. There is no `eval`, no `new Function`, no `import()`, no
 * `Function` constructor and no dynamic property access on an expression anywhere in this module or
 * its component. The spec's own `UNRESTRICTED_CODE_EXECUTION` rule is enforced by the *service*
 * refusing to compile at all; the console simply cannot run a candidate's source even by accident.
 * `src/dsl/tokenize.test.ts` asserts that property against the module's own source text.
 *
 * ## Fidelity rules
 *
 *  - **The characters on screen are the characters stored.** Highlighting is applied by wrapping
 *    tokens in spans; it never inserts, removes or reorders a character. Whitespace between tokens
 *    is emitted verbatim from the source. A reader can therefore trust the text as the record.
 *  - The two honest exceptions are reported rather than hidden: a token the grammar has no
 *    production for (for example `#`, which appears in some *raw* ledger sources as a
 *    pseudo-comment line the compiler rejects) is classified `unexpected`, and an unterminated
 *    string or malformed number is classified `invalid`. Both render with a visible warning.
 *  - Canonical form is ALREADY the project's prettiest form (CR6/CR7: one block key per line,
 *    operators spaced, named arguments after positional). So "pretty-printing" is: split the block
 *    into its lines, split each line into key and value at the first `:`, and colour the tokens.
 *    Nothing is reflowed.
 */
import { canonicalSpacing } from "./spacing";

export type TokenKind = "number" | "identifier" | "string" | "punctuation";

/**
 * The display role of a token. Closed: every token gets exactly one, and an unrecognised bare name
 * becomes `parameter`, because that is precisely what the compiler would call it (R20).
 */
export type TokenRole =
  | "block_key"
  | "unknown_block_key"
  | "operator"
  | "alias"
  | "boolean"
  | "keyword"
  | "field"
  | "field_windowed"
  | "parameter"
  | "number"
  | "string"
  | "operator_symbol"
  | "punctuation"
  | "refused_surface"
  | "unexpected"
  | "invalid";

export interface Token {
  kind: TokenKind;
  role: TokenRole;
  /** The exact characters from the source. */
  text: string;
  start: number;
  end: number;
}

export interface DslLine {
  /** The block key as written, or null for a bare fragment line. */
  key: string | null;
  /** The value exactly as it appears after the colon (leading/trailing space trimmed). */
  value: string;
  /** The type this line's key must obey, when the key is one of the closed seven. */
  keyKind: "name" | "expression" | "number" | null;
  /** True when a colon was present but the key is not one of the closed seven. */
  unknownKey: boolean;
  /** The whole line, character for character. */
  raw: string;
  tokens: Token[];
}

export interface TokenizedSource {
  lines: DslLine[];
  /** True when the text is a single bare expression with no `key:` prefix (a fragment unit). */
  fragment: boolean;
  /** Every token of the source, in order. */
  tokens: Token[];
  /** Problems a reader must see: an unexpected character, a bad literal, a stray `#` line. */
  problems: string[];
}

/* ------------------------------------------------------------------------------------------------
 * The frozen vocabularies. Transcribed from src/aiquant/search/dsl/grammar.py so the console and the
 * compiler agree by construction; `tokenize.test.ts` pins each list against this file's own copy.
 * ---------------------------------------------------------------------------------------------- */

/** The closed block-key set, in the frozen CR7 order. */
export const BLOCK_KEYS = ["strategy", "score", "mask", "portfolio", "gross_limit", "decision", "execution"] as const;

/** Which of those carry an expression, which a bare name, which a number. */
export const KEY_KINDS: Record<string, "name" | "expression" | "number"> = {
  strategy: "name",
  score: "expression",
  mask: "expression",
  portfolio: "name",
  gross_limit: "number",
  decision: "name",
  execution: "name",
};

/** `FROZEN_OPERATORS` — the eight call-shaped operators. */
export const OPERATORS = [
  "lag",
  "trailing_mean",
  "trailing_sd",
  "delta",
  "rank",
  "zscore",
  "sign",
  "clip",
] as const;

/** The one alias: `momentum` resolves to `delta` (CR1/R12). */
export const ALIASES: Record<string, string> = { momentum: "delta" };

/** `AND`/`OR`/`NOT` — uppercase only. Lowercase forms are ordinary (and invalid) symbols. */
export const BOOLEANS = ["AND", "OR", "NOT"] as const;

/** The named-argument keywords. `center=`/`centered=` are recognised and always refused. */
export const KEYWORDS = ["days", "n", "universe", "center", "centered"] as const;

/** The declared market-data fields (`types.py::FIELDS`). Everything else bare is a parameter. */
export const FIELDS = [
  "close",
  "ret_1d",
  "volatility",
  "quote_volume",
  "dollar_volume",
  "funding_rate",
  "past_funding_sum",
  "eligible",
] as const;

/** Fields that must be written in call form (`past_funding_sum(days=n)`). */
export const WINDOWED_FIELDS = ["past_funding_sum", "volatility"] as const;

/** The 37 names the grammar recognises AND refuses, so the UI can colour them as dangerous. */
export const REFUSED_SURFACES = [
  "eval",
  "exec",
  "compile",
  "import",
  "__import__",
  "getattr",
  "setattr",
  "globals",
  "locals",
  "lambda",
  "system",
  "popen",
  "subprocess",
  "os",
  "read_csv",
  "read_parquet",
  "read_json",
  "read_table",
  "open",
  "file",
  "path",
  "pathlib",
  "load",
  "http_get",
  "http_post",
  "requests",
  "socket",
  "urllib",
  "urlopen",
  "fetch",
  "download",
  "join",
  "merge",
  "merge_asof",
  "asof_join",
  "lookup",
] as const;

/** The punctuation set, longest first — the order matters, because `<=` must beat `<`. */
export const PUNCTUATION = ["<=", ">=", "==", "<", ">", "(", ")", ",", "=", "+", "-", "*", "/"] as const;

/** Operators that render as an infix symbol rather than a call. */
export const INFIX_SYMBOLS = ["<=", ">=", "==", "<", ">", "+", "-", "*", "/"] as const;

const IDENT_START = /[A-Za-z_]/;
const IDENT_BODY = /[A-Za-z0-9_]/;
/** `_NUMBER_RE`. The tokenizer scans greedily and then validates, exactly as the grammar does. */
const NUMBER_RE = /^-?[0-9]+(?:\.[0-9]+)?$/;
/** The grammar's own line split: `^([A-Za-z_][A-Za-z0-9_]*)[ \t]*:[ \t]*(.*)$`. */
const BLOCK_LINE_RE = /^([A-Za-z_][A-Za-z0-9_]*)[ \t]*:[ \t]*(.*)$/;

/* ------------------------------------------------------------------------------------------------
 * Classification
 * ---------------------------------------------------------------------------------------------- */

/** The role of a bare identifier. Order is the grammar's own precedence of meaning. */
export function classifyIdentifier(name: string): TokenRole {
  if ((BOOLEANS as readonly string[]).includes(name)) return "boolean";
  if ((OPERATORS as readonly string[]).includes(name)) return "operator";
  if (name in ALIASES) return "alias";
  if ((KEYWORDS as readonly string[]).includes(name)) return "keyword";
  if ((WINDOWED_FIELDS as readonly string[]).includes(name)) return "field_windowed";
  if ((FIELDS as readonly string[]).includes(name)) return "field";
  if ((REFUSED_SURFACES as readonly string[]).includes(name)) return "refused_surface";
  // A bare name that is none of the above is a declared tunable parameter symbol (R20): the
  // compiler counts it as one, so the console labels it as one.
  return "parameter";
}

/**
 * The grammar's minus rule: `-` begins a numeric literal only when the previous non-whitespace
 * character is not identifier-body and not a closing bracket. So `clip(ret_1d, -1/10, 1/4)` has the
 * literal `-1`, while `close - ret_1d` has the operator `-`.
 */
function minusIsSign(text: string, index: number): boolean {
  for (let i = index - 1; i >= 0; i -= 1) {
    // `charAt` is used throughout this tokenizer rather than `text[i]`: it returns "" past the end
    // of the string instead of `undefined`, so every character test is a test of a real string.
    const character = text.charAt(i);
    if (character === " " || character === "\t" || character === "\n" || character === "\r") continue;
    if (IDENT_BODY.test(character)) return false;
    if (character === ")" || character === "]") return false;
    return true;
  }
  return true;
}

/**
 * Tokenize DSL text.
 *
 * Never throws and never evaluates: malformed input produces `problems` and tokens marked
 * `invalid`/`unexpected`, so the console can SHOW a broken source rather than refuse to render it.
 * The grammar's own tokenizer would raise on these inputs; here they are data.
 */
export function tokenize(source: string): { tokens: Token[]; problems: string[] } {
  const tokens: Token[] = [];
  const problems: string[] = [];
  let index = 0;

  while (index < source.length) {
    const character = source.charAt(index);

    if (character === " " || character === "\t" || character === "\n" || character === "\r") {
      index += 1;
      continue;
    }

    // Numbers (including a sign the grammar reads as part of the literal).
    const signedLiteral =
      character === "-" && minusIsSign(source, index) && /[0-9]/.test(source.charAt(index + 1));
    if (/[0-9]/.test(character) || signedLiteral) {
      const start = index;
      // Consume the sign FIRST when it belongs to the literal: the grammar's own scanner then reads
      // digits and dots greedily. Starting the scan on the `-` would consume nothing at all, which
      // is why this line and the progress guard below both exist.
      if (signedLiteral) index += 1;
      while (index < source.length && (/[0-9]/.test(source.charAt(index)) || source.charAt(index) === ".")) index += 1;
      let text = source.slice(start, index);
      // The `days=30d` suffix: a NUMBER immediately followed by the identifier `d` consumes it.
      if (source.charAt(index) === "d" && !IDENT_BODY.test(source.charAt(index + 1))) {
        text += "d";
        index += 1;
      }
      // A progress guard: every branch of this loop must advance, or a malformed source could spin.
      // The sign case above is exactly how a scanner without this guard can stall.
      if (index === start) index += 1;
      if (NUMBER_RE.test(text.replace(/d$/, ""))) {
        tokens.push({ kind: "number", role: "number", text, start, end: index });
      } else {
        tokens.push({ kind: "number", role: "invalid", text, start, end: index });
        problems.push(`malformed numeric literal ${JSON.stringify(text)}`);
      }
      continue;
    }

    if (IDENT_START.test(character)) {
      const start = index;
      while (index < source.length && IDENT_BODY.test(source.charAt(index))) index += 1;
      const text = source.slice(start, index);
      tokens.push({ kind: "identifier", role: classifyIdentifier(text), text, start, end: index });
      continue;
    }

    if (character === '"') {
      const start = index;
      index += 1;
      // The grammar has NO escape syntax: the string ends at the next `"`, full stop.
      const closing = source.indexOf('"', index);
      if (closing === -1) {
        const text = source.slice(start);
        tokens.push({ kind: "string", role: "invalid", text, start, end: source.length });
        problems.push("unterminated string literal");
        index = source.length;
        continue;
      }
      index = closing + 1;
      tokens.push({ kind: "string", role: "string", text: source.slice(start, index), start, end: index });
      problems.push(
        "a string literal appears here: the grammar has no production for a file or URL surface, so this source cannot compile",
      );
      continue;
    }

    const punctuation = PUNCTUATION.find((candidate) => source.startsWith(candidate, index));
    if (punctuation !== undefined) {
      const role: TokenRole = (INFIX_SYMBOLS as readonly string[]).includes(punctuation)
        ? "operator_symbol"
        : "punctuation";
      tokens.push({ kind: "punctuation", role, text: punctuation, start: index, end: index + punctuation.length });
      index += punctuation.length;
      continue;
    }

    tokens.push({ kind: "punctuation", role: "unexpected", text: character, start: index, end: index + 1 });
    problems.push(
      character === "#"
        ? "the grammar has no comment syntax: a `#` line is non-compilable text, not a comment"
        : `unexpected character ${JSON.stringify(character)} (the grammar has no production for it)`,
    );
    index += 1;
  }

  return { tokens, problems };
}

/**
 * Split a DSL source into display lines, each with its key and its tokens.
 *
 * Blank lines are dropped (the grammar drops them) and each remaining line is matched against the
 * grammar's own block-line regex. A line with no `key:` prefix is a fragment line; when the whole
 * source is such a line, the unit is a fragment.
 */
export function tokenizeSource(source: string): TokenizedSource {
  const lines: DslLine[] = [];
  const problems: string[] = [];

  for (const raw of source.split("\n")) {
    const trimmed = raw.replace(/[ \t]+$/, "").trim();
    if (trimmed === "") continue;

    const match = BLOCK_LINE_RE.exec(trimmed);
    let key: string | null = null;
    let value = trimmed;
    let keyKind: "name" | "expression" | "number" | null = null;
    let unknownKey = false;

    if (match !== null) {
      // The regex has two capture groups; `?? ""` keeps the strict index checker honest without
      // changing behaviour (a group that did not participate would be "" in the grammar's own regex
      // path too).
      key = match[1] ?? "";
      value = match[2] ?? "";
      keyKind = key in KEY_KINDS ? (KEY_KINDS[key] ?? null) : null;
      unknownKey = keyKind === null;
      if (unknownKey) {
        problems.push(
          `unknown block key ${JSON.stringify(key)}; the closed key set is ${JSON.stringify([...BLOCK_KEYS])}`,
        );
      }
      if (value.trim() === "") problems.push(`block key ${JSON.stringify(key)} carries no value`);
    }

    const { tokens, problems: lineProblems } = tokenize(value);
    problems.push(...lineProblems);
    lines.push({ key, value, keyKind, unknownKey, raw: trimmed, tokens });
  }

  const only = lines.length === 1 ? lines[0] : undefined;
  const fragment = only !== undefined && only.key === null;
  return { lines, tokens: lines.flatMap((line) => line.tokens), fragment, problems };
}

/**
 * The value of every expression-bearing line, rendered with CANONICAL spacing (CR6).
 *
 * This is a *second, cosmetic* rendering offered beside the exact stored text — never a
 * replacement for it, and never used for identity (the canonical hash is over the stored bytes, and
 * re-spacing a canonical string is a no-op, which is the point of showing both).
 */
export function canonicalValues(source: string): { key: string | null; spaced: string }[] {
  return tokenizeSource(source).lines.map((line) => ({
    key: line.key,
    spaced: canonicalSpacing(line.tokens),
  }));
}

/** Re-exported so the component and its test agree on the spacing rule. */
export { canonicalSpacing };
