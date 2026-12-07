"use client";

import { ChevronDown, ShieldCheck, Sparkles } from "lucide-react";
import { findPreset, PRESETS } from "@/lib/presets";
import type { Options, SetOption } from "@/lib/types";
import { BackgroundField } from "./BackgroundField";
import { FramingOptions, Toggle } from "./FramingOptions";

type Props = {
  options: Options;
  set: SetOption;
  setPreset: (id: string) => void;
  resetFraming: () => void;
};

const COPY_HELP: Record<string, string> = {
  "us-2x2":
    "2 copies per sheet, with space around and between them for cutting.",
  "35x45": "Choose 4, 6 or 8 copies, with cutting space between photos.",
};

export function SetupPanel({ options, set, setPreset, resetFraming }: Props) {
  const preset = findPreset(options.preset);
  return (
    <div className="editor-inner">
      <div className="field">
        <label>
          Photo size <span>Required</span>
        </label>
        <div className="select-wrap">
          <select
            value={options.preset}
            onChange={(e) => setPreset(e.target.value)}
          >
            {PRESETS.map((p) => (
              <option key={p.id} value={p.id}>
                {p.label} — {p.name}
              </option>
            ))}
          </select>
          <ChevronDown size={16} />
        </div>
        <div className="field-help">
          {preset.keepsFrame ? preset.details : `${preset.details} at 600 DPI`}
        </div>
      </div>

      <div className="hr" />
      <div className="section-label">
        <span>BACKGROUND</span>
        <Sparkles size={15} />
      </div>
      <BackgroundField options={options} set={set} />

      <div className="hr" />
      <div className="section-label">
        <span>DOCUMENT PHOTO FINISH</span>
        <ShieldCheck size={15} />
      </div>
      <Toggle
        checked={options.natural_retouch}
        onChange={(v) => set("natural_retouch", v)}
      >
        Studio skin cleanup (removes shine, evens tone)
      </Toggle>
      {!preset.keepsFrame && (
        <FramingOptions options={options} set={set} onReset={resetFraming} />
      )}

      {!preset.keepsFrame && (
        <div className="field">
          <label htmlFor="copies">How many copies would you like?</label>
          <div className="select-wrap">
            <select
              id="copies"
              disabled={preset.copyCounts.length < 2}
              value={options.copies}
              onChange={(e) => set("copies", Number(e.target.value))}
            >
              {preset.copyCounts.map((count) => (
                <option key={count} value={count}>
                  {count} {count === 1 ? "copy" : "copies"}
                </option>
              ))}
            </select>
            <ChevronDown size={16} />
          </div>
          <p className="field-help">
            {COPY_HELP[options.preset] ??
              "Exact photo dimensions are preserved, with space for cutting."}
          </p>
        </div>
      )}
    </div>
  );
}
