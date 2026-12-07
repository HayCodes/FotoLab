"use client";

import { Check, Download, FileText, Image as ImageIcon } from "lucide-react";
import type { ExportType } from "@/lib/types";

type Props = {
  enabled: boolean;
  /** Original size has no print layout, so only the single photo is offered. */
  singleOnly: boolean;
  downloading: ExportType | null;
  onDownload: (format: ExportType) => void;
};

const CARDS = [
  {
    title: "Single photograph",
    text: "High-resolution individual photo",
    icon: <ImageIcon size={23} />,
    iconClass: "image-icon",
    formats: [
      ["png", "PNG"],
      ["jpg", "JPG"],
    ],
  },
  {
    title: "4 × 6 print sheet",
    text: "Landscape · your selected number of copies",
    icon: <FileText size={23} />,
    iconClass: "word-icon",
    formats: [
      ["docx", "Editable Word"],
      ["pdf", "PDF"],
      ["sheet-png", "PNG"],
    ],
  },
] as const;

export function ExportSection({ enabled, singleOnly, downloading, onDownload }: Props) {
  return (
    <section className="export-section">
      <div className="export-heading">
        <div>
          <h2>Export your photo</h2>
        </div>
        <span className="ready">
          <Check size={14} /> 600 DPI output
        </span>
      </div>
      <div className="exports">
        {(singleOnly ? CARDS.slice(0, 1) : CARDS).map((card) => (
          <div className="export-card" key={card.title}>
            <div className={`export-icon ${card.iconClass}`}>{card.icon}</div>
            <div className="export-copy">
              <h3>{card.title}</h3>
              <p>{card.text}</p>
            </div>
            <div className="export-actions">
              {card.formats.map(([format, label]) => (
                <button key={format} disabled={!enabled || !!downloading} onClick={() => onDownload(format)}>
                  {downloading === format ? "Working..." : label} <Download size={14} />
                </button>
              ))}
            </div>
          </div>
        ))}
      </div>
    </section>
  );
}
