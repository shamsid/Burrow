import type { FitLabel } from "../lib/api";
import { FIT } from "../lib/format";

export function FitBadge({ fit }: { fit: FitLabel }) {
  if (!fit) return null;
  const f = FIT[fit];
  return (
    <span className={`badge ${f.tone}`}>
      <span aria-hidden="true">{f.mark}</span>
      {f.text}
    </span>
  );
}
