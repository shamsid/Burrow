import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { Answer } from "../components/Answer";
import { answerShape, fileKind, isNumericCell } from "../lib/answerShape";

const STATEMENT = [
  "Here are the transactions [1].",
  "",
  "| Date | Description | Amount |",
  "| --- | --- | --- |",
  "| 03 Nov 2026 | Grocery Mart | $54.20 |",
  "| 05 Nov 2026 | Payment received | (1,200.00) |",
  "| 09 Nov 2026 | Coffee House | $4.75 |",
].join("\n");

describe("answerShape", () => {
  it("reads one short sentence as a fact", () => {
    expect(answerShape("The bank is Chase [1].")).toBe("fact");
  });
  it("reads records as a table, steps as a list, and the rest as prose", () => {
    expect(answerShape(STATEMENT)).toBe("table");
    expect(answerShape("1. Open the app\n2. Sign in")).toBe("list");
    expect(answerShape("First paragraph.\n\nSecond paragraph that goes on.")).toBe("prose");
  });
});

describe("isNumericCell", () => {
  it("knows amounts, counts and percentages from words and dates", () => {
    for (const t of ["$54.20", "(1,200.00)", "-12", "₹ 3,400 CR", "12.5%", "1,200 USD", "42 [2]"])
      expect(isNumericCell(t), t).toBe(true);
    for (const t of ["03 Nov 2026", "2026-11-03", "Grocery Mart", "Page 3", ""])
      expect(isNumericCell(t), t).toBe(false);
  });
});

describe("fileKind", () => {
  it("names a file's type from its extension", () => {
    expect(fileKind("statement.pdf")).toBe("PDF");
    expect(fileKind("README")).toBeNull();
  });
});

describe("Answer", () => {
  const props = { citations: [], openPassageId: null, onOpenSource: () => {} };

  it("draws a table with figures on the right, its row count and a copy button", async () => {
    const writeText = vi.fn(async () => {});
    Object.assign(navigator, { clipboard: { writeText } });
    const { container } = render(<Answer content={STATEMENT} {...props} />);
    expect(container.querySelector(".answer")?.getAttribute("data-shape")).toBe("table");
    // The shape must not turn the whole answer into the table card: prose stays outside it.
    expect(container.querySelector(".answer")?.classList.contains("answer-table")).toBe(false);
    expect(container.querySelectorAll(".answer-table")).toHaveLength(1);
    expect(container.querySelector(".answer > .answer-table")).toBeTruthy();
    const table = screen.getByRole("table");
    const amounts = within(table).getAllByRole("cell").filter((c) => c.classList.contains("num"));
    expect(amounts.map((c) => c.textContent)).toEqual(["$54.20", "(1,200.00)", "$4.75"]);
    expect(within(table).getByRole("columnheader", { name: "Amount" }).classList.contains("num")).toBe(true);
    expect(within(table).getByRole("columnheader", { name: "Date" }).classList.contains("num")).toBe(false);
    expect(screen.getByText("3 rows")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Copy table" }));
    await screen.findByRole("button", { name: "Copied" });
    expect(writeText).toHaveBeenCalledWith(
      "Date\tDescription\tAmount\n03 Nov 2026\tGrocery Mart\t$54.20\n05 Nov 2026\tPayment received\t(1,200.00)\n09 Nov 2026\tCoffee House\t$4.75",
    );
  });

  it("marks a one-line answer as a fact", () => {
    const { container } = render(<Answer content="The bank is Chase." {...props} />);
    expect(container.querySelector(".answer-fact")).toBeTruthy();
  });
});
