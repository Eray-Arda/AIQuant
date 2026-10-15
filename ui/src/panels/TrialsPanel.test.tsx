/**
 * The Trials panel.
 *
 * Beyond the rendering, this file exercises the DSL identity check for real: the fixture's digest is
 * computed with the same WebCrypto the browser uses, so a passing "identity verified" badge means
 * the component genuinely hashed the text it displays.
 */
import { render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { serveConsole } from "../test/console-support";
import { PROMOTED_CANDIDATE, TRIALS_ABSENT, TRIALS_AVAILABLE, TRIALS_EMPTY, TRIALS_NO_DSL } from "../test/console-fixtures";
import { toHex } from "../artifacts/verify";
import { TrialsPanel } from "./TrialsPanel";

vi.mock("../console/client", async () => {
  const support = await import("../test/console-support");
  return { readConsoleJson: support.readConsoleJsonMock };
});

beforeEach(() => {
  serveConsole({ "/trials": TRIALS_AVAILABLE });
});

/** The bare hex SHA-256 of a string, computed with the platform's own WebCrypto. */
async function digestOf(text: string): Promise<string> {
  const bytes = new TextEncoder().encode(text);
  const digest = await crypto.subtle.digest("SHA-256", bytes.buffer as ArrayBuffer);
  return toHex(new Uint8Array(digest));
}

describe("TrialsPanel — a candidate", () => {
  it("renders the id, the family, the state and the timestamps", async () => {
    render(<TrialsPanel />);
    expect(await screen.findByText("att-0001")).toBeInTheDocument();
    expect(screen.getByText("cross_sectional_reversal")).toBeInTheDocument();
    expect(screen.getAllByText("frozen_for_validation").length).toBeGreaterThan(0);
    expect(screen.getByText("2026-10-12T09:09:00.000000Z")).toBeInTheDocument();
    expect(screen.getByText("cal-zero-edge-0001")).toBeInTheDocument();
  });

  it("renders the DSL source readably, tokenized and with its block keys", async () => {
    render(<TrialsPanel />);
    await screen.findByText("att-0001");
    const source = screen.getByLabelText("canonical_dsl source");
    expect(source).toBeInTheDocument();
    expect(within(source).getByText("strategy")).toBeInTheDocument();
    expect(within(source).getByText("rank")).toBeInTheDocument();
    expect(within(source).getByText("close")).toBeInTheDocument();
    // The token table is available for a reader who wants to check the classification.
    expect(screen.getByText(/Tokens \(/)).toBeInTheDocument();
  });

  it("classifies the tokens by the frozen roles", async () => {
    render(<TrialsPanel />);
    await screen.findByText("att-0001");
    // `momentum` is an ALIAS, not an operator — the panel must say so.
    expect(screen.getAllByText(/Token roles/).length).toBeGreaterThan(0);
    expect(screen.getAllByText("alias").length).toBeGreaterThan(0);
    expect(screen.getAllByText("field").length).toBeGreaterThan(0);
  });

  it("places the candidate on the registry's own lifecycle chain", async () => {
    render(<TrialsPanel />);
    await screen.findByText("att-0001");
    const chain = screen.getByRole("list", { name: /lifecycle position 5 of 7/ });
    expect(chain).toBeInTheDocument();
    expect(within(chain).getByText(/the candidate is here: frozen_for_validation/)).toBeInTheDocument();
  });

  it("shows the parentage slots, stating when the record has none", async () => {
    render(<TrialsPanel />);
    await screen.findByText("att-0001");
    expect(screen.getByText(/the record states no parent ids/)).toBeInTheDocument();
    expect(screen.getByText(/no_predecessor/)).toBeInTheDocument();
    expect(screen.getByText(/this is not a retry/)).toBeInTheDocument();
  });

  it("shows the gate values and the recorded cost the provenance row states", async () => {
    render(<TrialsPanel />);
    await screen.findByText("att-0001");
    expect(screen.getByText("feasibility")).toBeInTheDocument();
    expect(screen.getByText("not_rejected")).toBeInTheDocument();
    expect(screen.getByText(/no_llm_in_0c/)).toBeInTheDocument();
  });

  it("shows the attempt's event history", async () => {
    render(<TrialsPanel />);
    await screen.findByText("att-0001");
    expect(screen.getByText(/Event history \(2\)/)).toBeInTheDocument();
  });
});

describe("TrialsPanel — the DSL identity check", () => {
  it("verifies the digest when the recorded hash is the digest of the text shown", async () => {
    const dsl = PROMOTED_CANDIDATE.canonical_dsl ?? "";
    const hash = await digestOf(dsl);
    serveConsole({
      "/trials": {
        ...TRIALS_AVAILABLE,
        candidates: [{ ...PROMOTED_CANDIDATE, canonical_hash: hash }],
      },
    });
    render(<TrialsPanel />);
    await screen.findByText("att-0001");
    expect(await screen.findByText(/identity verified/)).toBeInTheDocument();
  });

  it("says MISMATCH when the record's hash is not the digest of the text shown", async () => {
    // The default fixture carries a hash that is not the digest of its own source.
    render(<TrialsPanel />);
    await screen.findByText("att-0001");
    expect(await screen.findByText(/identity MISMATCH/)).toBeInTheDocument();
  });

  it("says no digest is recorded when the attempt states none", async () => {
    // A source IS recorded but the attempt carries no canonical hash: the source still renders, and
    // the badge must say the digest is missing rather than implying verification.
    serveConsole({
      "/trials": {
        ...TRIALS_AVAILABLE,
        candidates: [
          {
            ...PROMOTED_CANDIDATE,
            canonical_hash: null,
            canonical_hash_reason_code: "compilation_failed",
          },
        ],
      },
    });
    render(<TrialsPanel />);
    await screen.findByText("att-0001");
    expect(screen.getByText(/no digest recorded/)).toBeInTheDocument();
    // The reason appears on the badge and again on the canonical-hash field; both are honest.
    expect(screen.getAllByText(/compilation_failed/).length).toBeGreaterThan(0);
    // The source is still shown: the record has one, and hiding it would conceal the evidence.
    expect(screen.getByLabelText("canonical_dsl source")).toBeInTheDocument();
  });
});

describe("TrialsPanel — a candidate that never compiled", () => {
  it("shows an honest absent state for the source instead of an empty code block", async () => {
    serveConsole({ "/trials": TRIALS_NO_DSL });
    render(<TrialsPanel />);
    await screen.findByText("att-0003");
    expect(screen.getByText("No DSL source is recorded")).toBeInTheDocument();
    expect(screen.getByText(/The registry gives the reason: compilation_failed/)).toBeInTheDocument();
    expect(screen.queryByLabelText("canonical_dsl source")).not.toBeInTheDocument();
  });

  it("surfaces a disagreement between the row's state and the event-derived state", async () => {
    serveConsole({ "/trials": TRIALS_NO_DSL });
    render(<TrialsPanel />);
    await screen.findByText("att-0003");
    const banner = screen.getByText("The two state records disagree.").closest("p");
    expect(banner).not.toBeNull();
    // The banner names BOTH readings, so a reader can see which is which.
    expect(within(banner as HTMLElement).getByText("invalid")).toBeInTheDocument();
    expect(within(banner as HTMLElement).getByText("screened")).toBeInTheDocument();
  });
});

describe("TrialsPanel — the registry itself", () => {
  it("shows the registry's path and digest, so a number can be traced to bytes", async () => {
    render(<TrialsPanel />);
    await screen.findByText("att-0001");
    expect(screen.getByText("data/registry.sqlite")).toBeInTheDocument();
    expect(screen.getAllByText(/sha256 bbbbbbbbbbbb/).length).toBeGreaterThan(0);
  });

  it("labels its counts as a tally of the rows rendered, not as a statistic", async () => {
    render(<TrialsPanel />);
    await screen.findByText("att-0001");
    expect(screen.getByText("tally of the rows rendered below")).toBeInTheDocument();
    expect(screen.getByText("What is in the registry")).toBeInTheDocument();
  });

  it("states the lifecycle vocabulary and its terminal states", async () => {
    render(<TrialsPanel />);
    await screen.findByText("att-0001");
    expect(screen.getByText(/The lifecycle the registry enforces/)).toBeInTheDocument();
    expect(screen.getByText(/invalid, duplicate, failed, rejected, final_decision/)).toBeInTheDocument();
  });

  it("says the registry records no holdout access, and why that is expected", async () => {
    render(<TrialsPanel />);
    await screen.findByText("att-0001");
    expect(screen.getByText("The registry records no holdout access.")).toBeInTheDocument();
    expect(screen.getByText(/never read \(PD51\)/)).toBeInTheDocument();
  });

  it("renders a registry with no candidates as an empty search, not a failed read", async () => {
    serveConsole({ "/trials": TRIALS_EMPTY });
    render(<TrialsPanel />);
    expect(await screen.findByText("The registry holds no candidates")).toBeInTheDocument();
    expect(screen.getByText(/an empty search, not a failed read/)).toBeInTheDocument();
  });

  it("explains a missing registry rather than showing zero candidates", async () => {
    serveConsole({ "/trials": TRIALS_ABSENT });
    render(<TrialsPanel />);
    expect(await screen.findByText("The registry does not exist at this path")).toBeInTheDocument();
    expect(screen.getByText(/opens the COPY with mode=ro/)).toBeInTheDocument();
    expect(screen.getByText(/not a registry with zero candidates/)).toBeInTheDocument();
  });
});
