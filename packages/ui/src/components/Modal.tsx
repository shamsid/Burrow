import { useEffect, useRef, type ReactNode } from "react";

const FOCUSABLE =
  'a[href], button:not([disabled]), textarea:not([disabled]), input:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])';

interface ModalProps {
  /** The id of the element that names the dialog. */
  labelledBy: string;
  /** Called by Escape, a backdrop press, or the dialog's own Cancel control. */
  onClose: () => void;
  children: ReactNode;
  role?: "dialog" | "alertdialog";
}

/**
 * The one modal every confirm and notice uses. Escape and a press on the
 * backdrop cancel, Tab stays inside, and focus returns to the control that
 * opened the dialog when it closes.
 */
export function Modal({ labelledBy, onClose, children, role = "alertdialog" }: ModalProps) {
  const box = useRef<HTMLDivElement>(null);
  const closeRef = useRef(onClose);
  closeRef.current = onClose;

  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    const node = box.current;
    // Cancel comes first in these dialogs, so the safe choice has focus first.
    const first = node?.querySelector<HTMLElement>("[data-autofocus]") ?? node?.querySelector<HTMLElement>(FOCUSABLE);
    (first ?? node)?.focus();

    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        closeRef.current();
        return;
      }
      if (e.key !== "Tab" || !node) return;
      const items = Array.from(node.querySelectorAll<HTMLElement>(FOCUSABLE));
      if (items.length === 0) {
        e.preventDefault();
        node.focus();
        return;
      }
      const firstItem = items[0];
      const lastItem = items[items.length - 1];
      const active = document.activeElement as HTMLElement | null;
      const outside = !active || !node.contains(active);
      if (e.shiftKey && (outside || active === firstItem)) {
        e.preventDefault();
        lastItem.focus();
      } else if (!e.shiftKey && (outside || active === lastItem)) {
        e.preventDefault();
        firstItem.focus();
      }
    };
    document.addEventListener("keydown", onKey, true);
    return () => {
      document.removeEventListener("keydown", onKey, true);
      previous?.focus?.();
    };
  }, []);

  return (
    <div
      className="dialog-backdrop"
      onMouseDown={(e) => {
        // Only a press that starts on the backdrop itself dismisses, so selecting
        // text inside the dialog and letting go outside can't close it.
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        className="card dialog stack"
        role={role}
        aria-modal="true"
        aria-labelledby={labelledBy}
        ref={box}
        tabIndex={-1}
      >
        {children}
      </div>
    </div>
  );
}
