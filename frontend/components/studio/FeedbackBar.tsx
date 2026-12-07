"use client";

import { ThumbsDown, ThumbsUp } from "lucide-react";

type Props = { rating: 1 | -1 | null; onRate: (rating: 1 | -1) => void };

/** Asks whether the result looks right; answers tune the app's defaults over time. */
export function FeedbackBar({ rating, onRate }: Props) {
  return (
    <div className="feedback-bar">
      <span>{rating ? "Thanks, that helps us improve." : "How does this photo look?"}</span>
      <button className={rating === 1 ? "chosen" : ""} aria-label="Looks good" onClick={() => onRate(1)}>
        <ThumbsUp size={15} />
      </button>
      <button className={rating === -1 ? "chosen" : ""} aria-label="Not right" onClick={() => onRate(-1)}>
        <ThumbsDown size={15} />
      </button>
      <small>Shares your settings only, never the photo.</small>
    </div>
  );
}
