"use client";

import { FileText } from "lucide-react";

type Props = {
  sheet: string;
  busy: boolean;
  hasPhoto: boolean;
  copies: number;
  preset: string;
  keepsFrame: boolean;
};

export function PrintPanel({ sheet, busy, hasPhoto, copies, preset, keepsFrame }: Props) {
  if (keepsFrame)
    return (
      <div className="editor-inner">
        <p className="field-help">
          Print layouts need a photo size. Choose one under Photo setup, or download your photo as PNG or JPG.
        </p>
      </div>
    );
  return (
    <div className="editor-inner">
      <div className="section-label">
        <span>4 × 6 INCH · LANDSCAPE</span>
        <FileText size={16} />
      </div>
      <div className="paper">
        <div className="paper-page">
          {sheet ? (
            // eslint-disable-next-line @next/next/no-img-element -- local blob URL
            <img src={sheet} alt={`Landscape print sheet with ${copies} copies`} />
          ) : (
            <span>{hasPhoto ? "Preparing your layout…" : "Upload a photo to see your print sheet"}</span>
          )}
        </div>
      </div>
      <p className="field-help" style={{ textAlign: "center" }}>
        {busy ? "Preparing your layout…" : `${copies} copies · exact photo dimensions · 600 DPI`}
      </p>
      <div className="field">
        <label>Paper size</label>
        <div className="static-value">6 inches wide × 4 inches tall · Landscape</div>
      </div>
      <p className="field-help">
        {preset === "us-2x2"
          ? "Two 2 × 2 inch photos, side by side with cutting space."
          : "Copies are arranged in balanced rows with space between photos for cutting."}{" "}
        Print at 100% / actual size on 4 × 6 paper.
      </p>
    </div>
  );
}
