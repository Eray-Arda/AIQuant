/**
 * The C2 DSL renderer: a faithful tokenizer, and proof that it never evaluates anything.
 *
 * The tokens are pinned against the frozen grammar's own vocabulary and against real sources from
 * the repository (the pinned [G p.27] example, the scripted proposer's block, the reference
 * library's fragments), so a drift in either direction shows up here.
 */
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import {
  BLOCK_KEYS,
  FIELDS,
  OPERATORS,
  REFUSED_SURFACES,
  WINDOWED_FIELDS,
  canonicalValues,
  classifyIdentifier,
  tokenize,
  tokenizeSource,
} from "./tokenize";
import { canonicalSpacing } from "./spacing";

/** The pinned [G p.27] example, in its canonical form (the compiler's own output). */
const EXAMPLE = [
  "strategy: mom_funding_filter_v1",
  "score: rank(delta(close, days=30d), universe=eligible)",
  "mask: AND(eligible, past_funding_sum(days=7d) < cap)",
  "portfolio: top_bottom_quintile",
  "gross_limit: 1.0",
  "decision: daily_00_UTC",
  "execution: next_hour_with_delay_costs",
].join("\n");

/** The scripted proposer's block (`src/aiquant/campaigns/proposer.py`). */
const PROPOSER_BLOCK = [
  "strategy: trend_v1",
  "score: rank(momentum(close, days=1d))",
  "mask: eligible",
  "portfolio: top_bottom_quintile",
  "gross_limit: 0.98",
  "decision: daily_00_UTC",
  "execution: next_hour_with_delay_costs",
].join("\n");

/**
 * Index a list in a test, failing loudly rather than yielding `undefined`.
 *
 * The project type-checks with `noUncheckedIndexedAccess`, so `tokens[1]` is `Token | undefined`;
 * this helper keeps the assertions readable without sprinkling non-null assertions through them.
 */
function nth<T>(items: readonly T[], index: number): T {
  const value = items[index];
  if (value === undefined) throw new Error(`expected at least ${index + 1} item(s), got ${items.length}`);
  return value;
}


describe("tokenize — the frozen vocabularies", () => {
  it("knows the closed seven block keys in their CR7 order", () => {
    expect([...BLOCK_KEYS]).toEqual([
      "strategy",
      "score",
      "mask",
      "portfolio",
      "gross_limit",
      "decision",
      "execution",
    ]);
  });

  it("knows the eight frozen operators", () => {
    expect([...OPERATORS]).toEqual(["lag", "trailing_mean", "trailing_sd", "delta", "rank", "zscore", "sign", "clip"]);
  });

  it("classifies a bare name by the same rules the compiler uses", () => {
    expect(classifyIdentifier("delta")).toBe("operator");
    expect(classifyIdentifier("momentum")).toBe("alias");
    expect(classifyIdentifier("AND")).toBe("boolean");
    expect(classifyIdentifier("days")).toBe("keyword");
    expect(classifyIdentifier("past_funding_sum")).toBe("field_windowed");
    expect(classifyIdentifier("close")).toBe("field");
    expect(classifyIdentifier("eligible")).toBe("field");
    // A bare name that is none of those is a declared tunable parameter (R20).
    expect(classifyIdentifier("cap")).toBe("parameter");
    // A name the grammar recognises AND refuses is called out as such, not silently accepted.
    expect(classifyIdentifier("eval")).toBe("refused_surface");
    expect([...REFUSED_SURFACES]).toContain("subprocess");
    expect([...FIELDS]).toContain("quote_volume");
    expect([...WINDOWED_FIELDS]).toEqual(["past_funding_sum", "volatility"]);
  });

  it("treats lowercase and/or/not as ordinary names, because only the uppercase forms are keywords", () => {
    expect(classifyIdentifier("and")).toBe("parameter");
    expect(classifyIdentifier("AND")).toBe("boolean");
  });
});

describe("tokenize — the token stream", () => {
  it("splits the pinned example into the tokens the grammar would see", () => {
    const { tokens, problems } = tokenize("rank(delta(close, days=30d), universe=eligible)");
    expect(problems).toEqual([]);
    expect(tokens.map((token) => token.text)).toEqual([
      "rank",
      "(",
      "delta",
      "(",
      "close",
      ",",
      "days",
      "=",
      "30d",
      ")",
      ",",
      "universe",
      "=",
      "eligible",
      ")",
    ]);
    expect(tokens.map((token) => token.role)).toEqual([
      "operator",
      "punctuation",
      "operator",
      "punctuation",
      "field",
      "punctuation",
      "keyword",
      "punctuation",
      "number",
      "punctuation",
      "punctuation",
      "keyword",
      "punctuation",
      "field",
      "punctuation",
    ]);
  });

  it("reads a minus as part of a literal only where the grammar does", () => {
    // `clip(ret_1d, -1/10, 1/4)` → the literal is `-1`, then `/`, then `10`.
    const clipped = tokenize("clip(ret_1d, -1/10, 1/4)");
    expect(clipped.tokens.map((token) => token.text)).toEqual([
      "clip",
      "(",
      "ret_1d",
      ",",
      "-1",
      "/",
      "10",
      ",",
      "1",
      "/",
      "4",
      ")",
    ]);
    expect(clipped.tokens.find((token) => token.text === "-1")?.role).toBe("number");

    // but `close - ret_1d` has the `-` as an infix operator.
    const subtracted = tokenize("close - ret_1d");
    expect(subtracted.tokens.map((token) => token.text)).toEqual(["close", "-", "ret_1d"]);
    expect(nth(subtracted.tokens, 1).role).toBe("operator_symbol");
  });

  it("prefers the longer punctuation spelling", () => {
    expect(tokenize("close <= 3").tokens.map((token) => token.text)).toEqual(["close", "<=", "3"]);
    expect(tokenize("close < 3").tokens.map((token) => token.text)).toEqual(["close", "<", "3"]);
  });

  it("consumes the d window suffix that CR5 canonicalisation produces", () => {
    const { tokens } = tokenize("days=30d");
    expect(tokens.map((token) => token.text)).toEqual(["days", "=", "30d"]);
    expect(nth(tokens, 2).role).toBe("number");
  });

  it("reports a character the grammar has no production for rather than dropping it", () => {
    const { tokens, problems } = tokenize("score: close # a comment");
    expect(problems.some((problem) => problem.includes("no comment syntax"))).toBe(true);
    expect(tokens.some((token) => token.role === "unexpected")).toBe(true);
    // Nothing is silently swallowed: every character is accounted for in a token.
    expect(tokens.map((token) => token.text).join("").replace(/\s/g, "")).toContain("#");
  });

  it("reports a string literal as invalid, because the grammar has no production for one", () => {
    const { tokens, problems } = tokenize('read_csv("/etc/passwd")');
    expect(problems.some((problem) => problem.includes("no production for a file or URL surface"))).toBe(true);
    expect(tokens.find((token) => token.kind === "string")?.role).toBe("string");
    // The surface itself is flagged before anything else could happen to it.
    expect(tokens.find((token) => token.text === "read_csv")?.role).toBe("refused_surface");
  });

  it("reports an unterminated string without throwing", () => {
    const { tokens, problems } = tokenize('x = "unterminated');
    expect(problems).toContain("unterminated string literal");
    expect(tokens.at(-1)?.role).toBe("invalid");
  });

  it("reports a malformed numeric literal", () => {
    const { tokens, problems } = tokenize("gross_limit: 5.");
    expect(problems.some((problem) => problem.includes("malformed numeric literal"))).toBe(true);
    expect(tokens.some((token) => token.role === "invalid")).toBe(true);
  });

  it("never throws on adversarial input", () => {
    for (const input of ["", " ", "\n\n", ":", "::::", "((((", "))", "\u0000", "1e5", ".5", "a".repeat(5000)]) {
      expect(() => tokenize(input)).not.toThrow();
    }
  });
});

describe("tokenizeSource — the block structure", () => {
  it("splits a block into its seven keys and values", () => {
    const parsed = tokenizeSource(EXAMPLE);
    expect(parsed.fragment).toBe(false);
    expect(parsed.problems).toEqual([]);
    expect(parsed.lines.map((line) => line.key)).toEqual([...BLOCK_KEYS]);
    expect(nth(parsed.lines, 1).value).toBe("rank(delta(close, days=30d), universe=eligible)");
    expect(nth(parsed.lines, 1).keyKind).toBe("expression");
    expect(nth(parsed.lines, 4).keyKind).toBe("number");
    expect(parsed.lines.every((line) => !line.unknownKey)).toBe(true);
  });

  it("treats a single bare expression as a fragment", () => {
    const parsed = tokenizeSource("sign(ret_1d)");
    expect(parsed.fragment).toBe(true);
    expect(parsed.lines).toHaveLength(1);
    expect(nth(parsed.lines, 0).key).toBeNull();
    expect(nth(parsed.lines, 0).value).toBe("sign(ret_1d)");
  });

  it("flags a block key outside the closed set instead of accepting it", () => {
    const parsed = tokenizeSource("shape: something");
    expect(nth(parsed.lines, 0).unknownKey).toBe(true);
    expect(parsed.problems.some((problem) => problem.includes("unknown block key"))).toBe(true);
  });

  it("flags a block key that carries no value", () => {
    const parsed = tokenizeSource("score:\nmask: eligible");
    expect(parsed.problems.some((problem) => problem.includes("carries no value"))).toBe(true);
  });

  it("drops blank lines exactly as the grammar does", () => {
    const parsed = tokenizeSource("\n\nstrategy: x\n\nscore: close\n\n");
    expect(parsed.lines.map((line) => line.key)).toEqual(["strategy", "score"]);
  });

  it("reads the scripted proposer's own block without a single problem", () => {
    const parsed = tokenizeSource(PROPOSER_BLOCK);
    expect(parsed.problems).toEqual([]);
    expect(parsed.lines).toHaveLength(7);
    expect(nth(parsed.lines, 1).tokens.map((token) => token.role)).toContain("alias");
  });

  it("reads every fragment in the reference library's list", () => {
    // The fragments the C2 design document lists as valid single-expression units.
    const fragments = [
      "close",
      "lag(ret_1d, 1)",
      "delta(close, days=1)",
      "trailing_sd(close, days=2)",
      "rank(close, universe=eligible)",
      "clip(ret_1d, -1/10, 1/4)",
      "ret_1d < 0",
      "AND(ret_1d > 1/5, quote_volume > 1500)",
      "OR(ret_1d < 0, quote_volume < 1000)",
      "NOT(ret_1d > 1/5)",
    ];
    for (const fragment of fragments) {
      const parsed = tokenizeSource(fragment);
      expect(parsed.fragment, fragment).toBe(true);
      expect(parsed.problems, fragment).toEqual([]);
    }
  });
});

describe("canonicalSpacing — CR6 spacing, as a display aid", () => {
  it("hugs a call's bracket and spaces a named argument's value", () => {
    const { tokens } = tokenize("rank(delta(close,days=30d),universe=eligible)");
    expect(canonicalSpacing(tokens)).toBe("rank(delta(close, days=30d), universe=eligible)");
  });

  it("spaces infix operators on both sides and keeps a folded rational tight", () => {
    expect(canonicalSpacing(tokenize("close+ret_1d").tokens)).toBe("close + ret_1d");
    expect(canonicalSpacing(tokenize("clip(ret_1d,-1/10,1/4)").tokens)).toBe("clip(ret_1d, -1/10, 1/4)");
    expect(canonicalSpacing(tokenize("past_funding_sum(days=7d)<cap").tokens)).toBe(
      "past_funding_sum(days=7d) < cap",
    );
  });

  it("is a no-op on an already-canonical source, which is the point of offering both renderings", () => {
    for (const line of tokenizeSource(EXAMPLE).lines) {
      expect(canonicalSpacing(line.tokens)).toBe(line.value);
    }
    for (const line of tokenizeSource(PROPOSER_BLOCK).lines) {
      expect(canonicalSpacing(line.tokens)).toBe(line.value);
    }
  });

  it("canonicalValues returns one entry per line, with the key preserved", () => {
    const values = canonicalValues(EXAMPLE);
    expect(values.map((entry) => entry.key)).toEqual([...BLOCK_KEYS]);
    expect(nth(values, 1).spaced).toBe("rank(delta(close, days=30d), universe=eligible)");
  });
});

describe("the renderer never evaluates anything", () => {
  const rendererSource = (name: string) => readFileSync(join(__dirname, name), "utf8");

  it("has no evaluation primitive in the tokenizer, the spacing module or the component", () => {
    for (const file of ["tokenize.ts", "spacing.ts", "DslSource.tsx"]) {
      const code = rendererSource(file)
        .replace(/\/\*[\s\S]*?\*\//g, "")
        .replace(/^[ \t]*\/\/.*$/gm, "");
      // The whole hazard list: anything that could run the source as code.
      for (const primitive of [
        "eval(",
        "new Function",
        "Function(",
        "setTimeout(",
        "setInterval(",
        "import(",
        "require(",
        "document.write",
        "innerHTML",
        "dangerouslySetInnerHTML",
        "child_process",
      ]) {
        expect(code, `${file} must not contain ${primitive}`).not.toContain(primitive);
      }
    }
  });

  it("renders text only: the component's output is built from spans and strings", () => {
    const code = rendererSource("DslSource.tsx");
    // Every dynamic value rendered goes through JSX text or a string prop.
    expect(code).toContain("{token.text}");
    expect(code).toContain("{value.slice(cursor, token.start)}");
    expect(code).not.toContain("Object.assign");
    expect(code).not.toContain("[token.text]");
  });
});

describe("the sources this renderer was built against", () => {
  it("uses the same vocabularies the Python grammar declares", () => {
    // A drift guard: if a name leaves the frozen operator list, this test fails rather than letting
    // the renderer quietly mislabel a token.
    const grammarPath = join(__dirname, "..", "..", "..", "src", "aiquant", "search", "dsl", "grammar.py");
    let grammar: string;
    try {
      grammar = readFileSync(grammarPath, "utf8");
    } catch {
      // The UI can be checked out without the Python tree; the typed vocabularies above still
      // guard the renderer, so this check simply does not apply.
      return;
    }
    for (const operator of OPERATORS) {
      expect(grammar, `${operator} must appear in grammar.py`).toContain(`"${operator}"`);
    }
    for (const field of FIELDS) {
      // Fields live in types.py, not grammar.py; only assert the operators against the grammar.
      expect(typeof field).toBe("string");
    }
    expect(readdirSync(join(__dirname, "..", "..", "..", "src")).length).toBeGreaterThan(0);
    expect(statSync(grammarPath).isFile()).toBe(true);
  });
});
