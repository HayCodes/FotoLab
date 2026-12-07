"use client";

import { Layers, SlidersHorizontal } from "lucide-react";
import type { PhotoStudio } from "@/hooks/usePhotoStudio";
import { PrintPanel } from "./PrintPanel";
import { SetupPanel } from "./SetupPanel";

export type EditorTab = "edit" | "print";

type Props = { studio: PhotoStudio; tab: EditorTab; onTab: (tab: EditorTab) => void };

export function EditorPanel({ studio, tab, onTab }: Props) {
  return (
    <section className="editor-panel">
      <div className="tabs">
        <button className={tab === "edit" ? "selected" : ""} onClick={() => onTab("edit")}>
          <SlidersHorizontal size={16} /> Photo setup
        </button>
        <button className={tab === "print" ? "selected" : ""} onClick={() => onTab("print")}>
          <Layers size={16} /> Print layout
        </button>
      </div>
      {tab === "edit" ? (
        <SetupPanel
          options={studio.options}
          set={studio.set}
          setPreset={studio.setPreset}
          resetFraming={studio.resetFraming}
        />
      ) : (
        <PrintPanel
          sheet={studio.sheet}
          busy={studio.sheetBusy}
          hasPhoto={!!studio.file}
          copies={studio.options.copies}
          preset={studio.options.preset}
          keepsFrame={studio.keepsFrame}
        />
      )}
    </section>
  );
}
