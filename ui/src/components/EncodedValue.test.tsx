/**
 * The encoded-number renderer — the component that keeps the backend's exactness signals
 * visible.
 *
 * The failure it exists to prevent: showing a rounded 15-significant-digit reading as if it
 * were the value, or showing a bare digest as if it were a number.
 */
import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import { EncodedValue } from "./EncodedValue";

describe("EncodedValue", () => {
  it("renders a plain decimal string exactly as published", () => {
    render(<EncodedValue value="0.494764912121859" />);
    expect(screen.getByText("0.494764912121859")).toBeInTheDocument();
  });

  it("marks an exact fraction string as exact", () => {
    render(<EncodedValue value="158697399614469/400000" />);
    expect(screen.getByText("158697399614469/400000")).toBeInTheDocument();
    expect(screen.getByText("exact fraction")).toBeInTheDocument();
  });

  it("flags an exact encoded value", () => {
    render(<EncodedValue value={{ decimal: "1000000", decimal_is_exact: true, fraction: "1000000" }} />);
    // The decimal and the exact fraction text are both published, so both appear.
    expect(screen.getAllByText("1000000").length).toBeGreaterThan(0);
    expect(screen.getByText("exact")).toBeInTheDocument();
  });

  it("flags a NON-exact encoded value as an approximation, not as the value", () => {
    render(<EncodedValue value={{ decimal: "0.494764912121859", decimal_is_exact: false }} />);
    expect(screen.getByText("≈15 s.f.")).toBeInTheDocument();
    expect(screen.queryByText("exact")).toBeNull();
  });

  it("reports the significant-digit count the artifact states", () => {
    render(
      <EncodedValue value={{ decimal: "0.9090268945325543", decimal_is_exact: false, decimal_significant_digits: 25 }} />,
    );
    expect(screen.getByText("≈25 s.f.")).toBeInTheDocument();
  });

  it("publishes the character count and digest when the exact text is withheld", () => {
    render(
      <EncodedValue
        value={{
          decimal: "0.494764912121859",
          decimal_is_exact: false,
          fraction_chars: 82773,
          fraction_sha256: "3baf33f5ec1acd4cbbfd230a069687922da8d4545dce678a3361a9fe1672584d",
        }}
      />,
    );
    expect(screen.getByText(/82773 chars/)).toBeInTheDocument();
  });

  it("shows the exact fraction text when the writer published it inline", () => {
    render(<EncodedValue value={{ decimal: "1.03746309893323", decimal_is_exact: false, fraction: "1257/1212" }} showExactText />);
    expect(screen.getByText("1257/1212")).toBeInTheDocument();
  });

  it("refuses to render a digest-only value as a number", () => {
    render(<EncodedValue value={{ fraction_sha256: "a".repeat(64) }} />);
    expect(screen.getByText("digest only")).toBeInTheDocument();
    expect(screen.getByText("exact value not published")).toBeInTheDocument();
    // No decimal anywhere: there is no number to show.
    expect(screen.queryByText(/^\d/)).toBeNull();
  });

  it("offers a percentage reading as a note beside the value, not instead of it", () => {
    render(<EncodedValue value="0.494764912121859" percent />);
    expect(screen.getByText("0.494764912121859")).toBeInTheDocument();
    expect(screen.getByText("49.48%")).toBeInTheDocument();
  });

  it("offers no percentage when the value is not a plain decimal", () => {
    render(<EncodedValue value="158697399614469/400000" percent />);
    expect(screen.queryByText(/%$/)).toBeNull();
  });

  it("renders an absent value as a dash, never as zero", () => {
    const { container } = render(<EncodedValue value={null} />);
    expect(container.textContent).toContain("—");
    expect(container.textContent).not.toContain("0");
  });

  it("renders a number primitive", () => {
    render(<EncodedValue value={2376} />);
    expect(screen.getByText("2376")).toBeInTheDocument();
  });
});
