// Owner ruling (1.7): a model sentence the claim verifier cleared (checked
// against the data, matched) carries no "commentary — not checked" label.
// Anything else a model wrote keeps it. The API decides "cleared"; the UI
// only renders it.
import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { MarkdownContent } from "@/components/chat/MarkdownContent";
import { COMMENTARY_LABEL, COMMENTARY_SUFFIX, parseReplySegments, type ReplySegment } from "@/lib/reply-segments";

const S = COMMENTARY_SUFFIX;
// The shape the API sends for "The mean age is 39.89. Customers skew young.":
// the first sentence cleared (no suffix), the second not checked.
const segments: ReplySegment[] = [
  { kind: "cleared", text: "The mean age is 39.89." },
  { kind: "plain", text: " " },
  { kind: "commentary", text: "Customers skew young." },
];
const content = `The mean age is 39.89. Customers skew young.${S}`;

describe("a cleared sentence", () => {
  it("is a valid segment kind", () => {
    expect(parseReplySegments(segments)).toEqual(segments);
    expect(parseReplySegments([{ kind: "verified", text: "x" }])).toBeNull();
  });

  it("has no label and no commentary styling; the unchecked sentence keeps both", () => {
    const { container } = render(<MarkdownContent content={content} segments={segments} />);
    const labels = container.querySelectorAll("[data-commentary-label]");
    expect(labels).toHaveLength(1);
    expect(labels[0]!.textContent).toBe(COMMENTARY_LABEL);
    const marked = [...container.querySelectorAll(".reply-commentary")].map((e) => e.textContent).join("");
    expect(marked).toBe("Customers skew young.");
    expect(container.textContent).toContain("The mean age is 39.89.");
  });

  it("nothing is labelled when every sentence is cleared, and nothing is shown as checked", () => {
    const all: ReplySegment[] = [{ kind: "cleared", text: "The mean age is 39.89." }];
    const { container } = render(<MarkdownContent content="The mean age is 39.89." segments={all} />);
    expect(container.querySelectorAll("[data-commentary-label]")).toHaveLength(0);
    expect(container.querySelectorAll(".reply-commentary")).toHaveLength(0);
    expect(container.textContent).not.toMatch(/[✓✔✅☑]/u);
  });

  it("a failed or unchecked model sentence is still labelled", () => {
    const only: ReplySegment[] = [{ kind: "commentary", text: "Customers skew young." }];
    const { container } = render(<MarkdownContent content={`Customers skew young.${S}`} segments={only} />);
    expect(container.querySelectorAll("[data-commentary-label]")).toHaveLength(1);
  });
});
