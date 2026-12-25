"use client";

import { AlertTriangle, X } from "lucide-react";

type Props = { message: string; onDismiss: () => void; onRetry?: () => void };

export function ErrorBanner({ message, onDismiss, onRetry }: Props) {
  if (!message) return null;
  return (
    <div className="error">
      <AlertTriangle size={18} />
      <span>{message}</span>
      {onRetry && (
        <button onClick={onRetry}>
          <b>Try again</b>
        </button>
      )}
      <button aria-label="Dismiss error" onClick={onDismiss}>
        <X size={16} />
      </button>
    </div>
  );
}
