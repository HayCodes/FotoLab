"use client";

import type { Options, SetOption } from "@/lib/types";

const SLIDERS = [
  ["Zoom", "zoom", 1, 1.3],
  ["Left / right", "offset_x", -1, 1],
  ["Up / down", "offset_y", -1, 1],
] as const;

type Props = { options: Options; set: SetOption; onReset: () => void };

export function FramingOptions({ options, set, onReset }: Props) {
  return (
    <details className="framing-options">
      <summary>Framing options</summary>
      <label className="checkbox-line">
        Framing{" "}
        <select
          value={options.framing_style}
          onChange={(e) => set("framing_style", e.target.value as Options["framing_style"])}
        >
          <option value="balanced">Studio (official head size, most shoulders)</option>
          <option value="strict">Strict (head mid-range)</option>
        </select>
      </label>
      <Toggle checked={options.straighten} onChange={(v) => set("straighten", v)}>
        Level head tilt (rigid rotation, face unchanged)
      </Toggle>
      <Toggle checked={options.shoulder_balance} onChange={(v) => set("shoulder_balance", v)}>
        Level shoulders (replaced background only; head untouched)
      </Toggle>
      <Toggle checked={options.refine_framing} onChange={(v) => set("refine_framing", v)}>
        Use hair-aware framing when available
      </Toggle>
      {SLIDERS.map(([label, key, min, max]) => (
        <div className="slider-field" key={key}>
          <div className="slider-label">
            <label htmlFor={key}>{label}</label>
            <span>{options[key].toFixed(2)}</span>
          </div>
          <input
            id={key}
            type="range"
            min={min}
            max={max}
            step="0.025"
            value={options[key]}
            onChange={(e) => set(key, Number(e.target.value))}
          />
        </div>
      ))}
      <button className="reset" onClick={onReset}>
        Reset framing
      </button>
    </details>
  );
}

export function Toggle({
  checked,
  onChange,
  children,
}: {
  checked: boolean;
  onChange: (value: boolean) => void;
  children: React.ReactNode;
}) {
  return (
    <label className="checkbox-line">
      <input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} /> {children}
    </label>
  );
}
