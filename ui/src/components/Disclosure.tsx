/**
 * A controlled disclosure: a button that reveals its children on demand.
 *
 * The minimized console puts every deep block behind one of these, and the panel tests assert that
 * the deep block is ABSENT from the document until the button is pressed. A native `<details>`
 * cannot make that assertion: its children are in the DOM even while closed. Rendering the body
 * only when open also keeps the default page cheap.
 */
import { useState, type ReactNode } from "react";

export interface DisclosureProps {
  /** The accessible name of the toggle; a ReactNode for a rich row summary. */
  summary: ReactNode;
  children: ReactNode;
  /** Extra class on the wrapper (for a row, a panel-level disclosure, ...). */
  className?: string;
  /** Start open. Omitted, the disclosure is collapsed. */
  defaultOpen?: boolean;
}

export function Disclosure({ summary, children, className, defaultOpen = false }: DisclosureProps) {
  const [open, setOpen] = useState(defaultOpen);
  return (
    <div className={`disclosure${className === undefined ? "" : ` ${className}`}`}>
      <button
        type="button"
        className="disclosure__toggle"
        aria-expanded={open}
        onClick={() => setOpen((value) => !value)}
      >
        <span className="disclosure__marker" aria-hidden="true">
          {open ? "-" : "+"}
        </span>
        <span className="disclosure__summary">{summary}</span>
      </button>
      {open ? <div className="disclosure__body">{children}</div> : null}
    </div>
  );
}
