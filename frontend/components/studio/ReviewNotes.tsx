import { NOTICE_CODES } from "@/lib/presets";
import type { PhotoWarning } from "@/lib/types";

export function ReviewNotes({ warnings }: { warnings: PhotoWarning[] }) {
  const shown = warnings.filter((w) => !NOTICE_CODES.has(w.code));
  if (!shown.length) return null;
  return (
    <section className="review-notes" aria-label="Photo review" role="status">
      <h2>Photo review</h2>
      <ul>
        {shown.map((item) => (
          <li key={item.code} className={item.severity}>
            {item.message}
          </li>
        ))}
      </ul>
    </section>
  );
}
