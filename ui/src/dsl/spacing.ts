/**
 * Canonical spacing for a token stream (CR6), as a display formatter.
 *
 * The frozen rules, from `src/aiquant/search/dsl/canonical.py::render_expression`:
 *
 *  - a call is `name(arg, arg)` — no space before `(`, `", "` between arguments;
 *  - a named argument is `days=30d` — the `=` is unspaced;
 *  - arithmetic and comparison are infix with single spaces: `close + ret_1d`, `close <= ret_1d`;
 *  - the boolean operators are rendered FUNCTIONAL in canonical form: `AND(a, b)`, never `a AND b`
 *    (the infix spelling is accepted on input and normalised away);
 *  - a folded rational prints tight: `-1/10`.
 *
 * This module only ever SPACES tokens that already exist. It cannot introduce, remove or reorder a
 * token, so a display built through it cannot misrepresent the stored bytes — and it does not
 * evaluate anything, not even the arithmetic it is spacing.
 */
import type { Token } from "./tokenize";

/** Tokens that hug the token before them. */
const NO_SPACE_BEFORE = new Set([")", ",", "=", "("]);
/** Tokens that are followed by no space. */
const NO_SPACE_AFTER = new Set(["(", "="]);
/** Infix operator symbols: a single space on both sides. */
const INFIX = new Set(["<=", ">=", "==", "<", ">", "+", "-", "*", "/"]);

/**
 * Render a token list with canonical spacing.
 *
 * `(` hugs a preceding identifier (a call) and is preceded by a space after an operator or a
 * comma (a grouping), which is the only place the two renderings differ.
 */
export function canonicalSpacing(tokens: readonly Pick<Token, "text" | "role">[]): string {
  // CR4 folds a constant `+ - * /`; CR6 then prints the folded rational TIGHT (`-1/10`), while an
  // unfolded division keeps its spaces (`1 / 0`). The display therefore needs to know which `/`
  // sits between two numeric literals.
  const tightDivision = new Set<number>();
  for (let index = 1; index < tokens.length - 1; index += 1) {
    if (tokens[index]?.text !== "/") continue;
    if (isNumber(tokens[index - 1]) && isNumber(tokens[index + 1])) tightDivision.add(index);
  }

  let out = "";
  for (let index = 0; index < tokens.length; index += 1) {
    const token = tokens[index];
    if (token === undefined) continue;
    const previous = index === 0 ? undefined : tokens[index - 1];

    const tightBefore = tightDivision.has(index);
    const tightAfter = tightDivision.has(index - 1);
    if (previous !== undefined && !tightBefore && !tightAfter && needsSpace(previous, token, index)) out += " ";
    out += token.text;
  }
  return out;
}

function isNumber(token: Pick<Token, "text" | "role"> | undefined): boolean {
  return token !== undefined && token.role === "number";
}

function needsSpace(
  previous: Pick<Token, "text" | "role">,
  token: Pick<Token, "text" | "role">,
  index: number,
): boolean {
  // A closing bracket, a comma and the `=` of a named argument all hug what precedes them.
  if (token.text === ")" || token.text === "," || token.text === "=") return false;
  // Nothing follows an opening bracket or an `=` with a space: `rank(delta(close, days=30d), …)`.
  if (previous.text === "(" || previous.text === "=") return false;
  // A call hugs its bracket: `delta(close)`, never `delta (close)`.
  if (token.text === "(") return false;
  // Infix operators take a single space on both sides: `close + ret_1d`, `close <= 3`.
  if (INFIX.has(token.text) || INFIX.has(previous.text)) return true;
  // A comma is followed by exactly one space.
  if (previous.text === ",") return true;
  // Everything else — calls, keywords, operands — is separated by one space.
  return index > 0;
}

/**
 * The canonical rendering of a whole block: block keys first (in the frozen CR7 order), each as
 * `key: value`, and a fragment as a single bare expression line.
 *
 * Because canonical form is already one-key-per-line, this is a display convenience rather than a
 * transformation; the stored text stays the authority and the panel shows both.
 */
export function reorderToCanonicalOrder(
  lines: readonly { key: string | null; tokens: readonly Pick<Token, "text" | "role">[] }[],
  keyOrder: readonly string[],
): { key: string | null; spaced: string }[] {
  const fragments = lines.filter((line) => line.key === null);
  const keyed = new Map(lines.filter((line) => line.key !== null).map((line) => [line.key as string, line]));
  const ordered = keyOrder
    .filter((key) => keyed.has(key))
    .map((key) => ({ key, spaced: canonicalSpacing(keyed.get(key)!.tokens) }));
  return [...fragments.map((line) => ({ key: null, spaced: canonicalSpacing(line.tokens) })), ...ordered];
}
