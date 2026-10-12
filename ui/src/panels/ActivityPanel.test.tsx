/**
 * The Activity panel.
 *
 * The central test is the truthfulness one: a job whose pid has exited renders as NOT RUNNING even
 * though its log file is present, recent, and ends with a line that looks like a success. That is
 * the failure mode the whole liveness design exists to prevent.
 */
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { serveConsole } from "../test/console-support";
import { ACTIVITY_DEAD_PID, ACTIVITY_NONE_RECORDED, ACTIVITY_RUNNING } from "../test/console-fixtures";
import { ActivityPanel } from "./ActivityPanel";

vi.mock("../console/client", async () => {
  const support = await import("../test/console-support");
  return { readConsoleJson: support.readConsoleJsonMock };
});

beforeEach(() => {
  serveConsole({ "/activity": ACTIVITY_RUNNING });
});

describe("ActivityPanel — a live job", () => {
  it("shows the pair, its pid, its elapsed time and its verdict", async () => {
    render(<ActivityPanel />);
    expect(await screen.findByText("PB5 frozen baselines — concurrent pair A + B")).toBeInTheDocument();
    expect(screen.getByText("pb5-baselines-pair")).toBeInTheDocument();
    expect(screen.getByText("zsh /tmp/pb5_pair_conc.sh")).toBeInTheDocument();
    expect(screen.getByText("running")).toBeInTheDocument();
    expect(screen.getByText("41337")).toBeInTheDocument();
    expect(screen.getByText(/4 h 26 m/)).toBeInTheDocument();
  });

  it("states the basis for its verdict rather than only a colour", async () => {
    render(<ActivityPanel />);
    await screen.findByText("PB5 frozen baselines — concurrent pair A + B");
    expect(screen.getByText(/the log advanced between the two observations/)).toBeInTheDocument();
  });

  it("states the byte range of the tail it shows", async () => {
    render(<ActivityPanel />);
    await screen.findByText("PB5 frozen baselines — concurrent pair A + B");
    expect(screen.getByText(/bytes 0–48 of 48/)).toBeInTheDocument();
    expect(screen.getByText(/the whole file/)).toBeInTheDocument();
    expect(screen.getByText(/PB5 A \+ B concurrent/)).toBeInTheDocument();
  });

  it("says it is live, so a viewer knows the view refreshes", async () => {
    render(<ActivityPanel />);
    await screen.findByText("PB5 frozen baselines — concurrent pair A + B");
    expect(screen.getByText(/live · re-read every 5 s/)).toBeInTheDocument();
    expect(screen.getByText("/console/activity")).toBeInTheDocument();
  });

  it("reports an unobserved log as unobserved rather than as a stall", async () => {
    serveConsole({ "/activity": { ...ACTIVITY_RUNNING, jobs: [{ ...ACTIVITY_RUNNING.jobs[0], log_advancing: null, verdict: "running_unconfirmed" }] } });
    render(<ActivityPanel />);
    await screen.findByText("PB5 frozen baselines — concurrent pair A + B");
    expect(screen.getByText("not yet observed twice")).toBeInTheDocument();
    expect(screen.getByText(/does not claim it yet/)).toBeInTheDocument();
    expect(screen.getByText("running · unconfirmed")).toBeInTheDocument();
  });

  it("names the declared artifacts and their state, linking the bytes that exist", async () => {
    render(<ActivityPanel />);
    await screen.findByText("PB5 frozen baselines — concurrent pair A + B");
    expect(screen.getByText("reports/pb5/baselines.json")).toBeInTheDocument();
    expect(screen.getByText("absent")).toBeInTheDocument();
    expect(screen.getByText("reports/pb5/baselines.md")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "open the bytes" })).toHaveAttribute(
      "href",
      "/artifacts/reports/pb5/baselines.md",
    );
  });
});

describe("ActivityPanel — a job whose process is gone", () => {
  it("renders NOT RUNNING even though the log is present and ends with a success line", async () => {
    serveConsole({ "/activity": ACTIVITY_DEAD_PID });
    render(<ActivityPanel />);
    await screen.findByText("PB5 frozen baselines — concurrent pair A + B");

    expect(screen.getByText("not running")).toBeInTheDocument();
    expect(screen.queryByText("running")).not.toBeInTheDocument();
    // The verdict basis and the elapsed-time note both name the exit; either is enough.
    expect(screen.getAllByText(/the process has exited/).length).toBeGreaterThan(0);
    expect(screen.getByText("does not exist")).toBeInTheDocument();
    // The log is still shown: hiding the evidence would be its own kind of lie.
    expect(screen.getByText(/PB5 CONCURRENT PAIR DONE/)).toBeInTheDocument();
  });

  it("labels the elapsed time as time-since-start, not as a runtime", async () => {
    serveConsole({ "/activity": ACTIVITY_DEAD_PID });
    render(<ActivityPanel />);
    await screen.findByText("PB5 frozen baselines — concurrent pair A + B");
    expect(screen.getByText(/how long ago it started, not how long it ran/)).toBeInTheDocument();
  });
});

describe("ActivityPanel — nothing recorded", () => {
  it("renders the clean no-jobs state, with the manifest's schema", async () => {
    serveConsole({ "/activity": ACTIVITY_NONE_RECORDED });
    render(<ActivityPanel />);
    expect(await screen.findByText("No jobs recorded")).toBeInTheDocument();
    expect(screen.getByText(/no jobs manifest at data\/runs\/jobs.json/)).toBeInTheDocument();
    expect(screen.getByText(/"schema_version": 1/)).toBeInTheDocument();
    // No fabricated job card.
    expect(screen.queryByText("running")).not.toBeInTheDocument();
  });

  it("says the endpoint is missing when the service does not answer it", async () => {
    serveConsole({});
    render(<ActivityPanel />);
    expect(await screen.findByText("The console service does not answer this endpoint")).toBeInTheDocument();
    expect(screen.getByText(/this is not a programme with nothing running/)).toBeInTheDocument();
  });
});

describe("ActivityPanel — malformed manifest entries", () => {
  it("shows the invalid entries beside the jobs that did load", async () => {
    serveConsole({
      "/activity": {
        ...ACTIVITY_RUNNING,
        invalid_entries: ['jobs[1] (no id) has no "label"'],
      },
    });
    render(<ActivityPanel />);
    await screen.findByText("PB5 frozen baselines — concurrent pair A + B");
    expect(screen.getByText("Manifest entries the console could not use")).toBeInTheDocument();
    expect(screen.getByText(/has no "label"/)).toBeInTheDocument();
  });
});

describe("ActivityPanel — the refresh control", () => {
  it("offers a refresh that re-reads the endpoint", async () => {
    const user = userEvent.setup();
    render(<ActivityPanel />);
    await screen.findByText("PB5 frozen baselines — concurrent pair A + B");

    serveConsole({ "/activity": { ...ACTIVITY_RUNNING, jobs: [], recorded: true } });
    await user.click(screen.getByRole("button", { name: "Refresh" }));

    expect(await screen.findByText("The manifest records no jobs")).toBeInTheDocument();
  });
});

describe("ActivityPanel — how liveness is decided", () => {
  it("explains the rule in the panel rather than only in the docs", async () => {
    render(<ActivityPanel />);
    await screen.findByText("PB5 frozen baselines — concurrent pair A + B");
    const section = screen.getByText("How liveness is decided").closest("section");
    expect(section).not.toBeNull();
    expect(within(section as HTMLElement).getByText(/the pid decides/)).toBeInTheDocument();
  });
});
