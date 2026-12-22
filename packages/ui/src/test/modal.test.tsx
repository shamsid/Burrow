import { fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { describe, expect, it } from "vitest";
import { Modal } from "../components/Modal";

function Harness({ onClose = () => {} }: { onClose?: () => void }) {
  return (
    <>
      <button type="button">Opener</button>
      <Modal labelledBy="test-title" onClose={onClose}>
        <h2 id="test-title">Delete this?</h2>
        <button type="button">Cancel</button>
        <button type="button" className="btn btn-danger">
          Delete
        </button>
      </Modal>
    </>
  );
}

function Openable() {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button type="button" onClick={() => setOpen(true)}>
        Opener
      </button>
      {open && (
        <Modal labelledBy="test-title" onClose={() => setOpen(false)}>
          <h2 id="test-title">Delete this?</h2>
          <button type="button" onClick={() => setOpen(false)}>
            Cancel
          </button>
        </Modal>
      )}
    </>
  );
}

describe("Modal", () => {
  it("labels the dialog and focuses the first control", () => {
    render(<Harness />);
    expect(screen.getByRole("alertdialog", { name: "Delete this?" })).toBeTruthy();
    expect(document.activeElement?.textContent).toBe("Cancel");
  });

  it("closes on Escape", () => {
    let closed = 0;
    render(<Harness onClose={() => closed++} />);
    fireEvent.keyDown(document, { key: "Escape" });
    expect(closed).toBe(1);
  });

  it("closes on a backdrop press, but not on a press inside the dialog", () => {
    let closed = 0;
    const { container } = render(<Harness onClose={() => closed++} />);
    fireEvent.mouseDown(screen.getByRole("alertdialog"));
    expect(closed).toBe(0);
    fireEvent.mouseDown(container.querySelector(".dialog-backdrop")!);
    expect(closed).toBe(1);
  });

  it("keeps Tab inside, in both directions", () => {
    render(<Harness />);
    const cancel = screen.getByRole("button", { name: "Cancel" });
    const del = screen.getByRole("button", { name: "Delete" });
    del.focus();
    fireEvent.keyDown(document, { key: "Tab" });
    expect(document.activeElement).toBe(cancel);
    fireEvent.keyDown(document, { key: "Tab", shiftKey: true });
    expect(document.activeElement).toBe(del);
  });

  it("returns focus to the control that opened it", async () => {
    render(<Openable />);
    const opener = screen.getByRole("button", { name: "Opener" });
    opener.focus();
    fireEvent.click(opener);
    expect(screen.getByRole("alertdialog")).toBeTruthy();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(document.activeElement).toBe(opener);
  });
});
