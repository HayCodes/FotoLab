"use client";

import { Check } from "lucide-react";
import { BACKGROUNDS } from "@/lib/presets";
import type { Options, SetOption } from "@/lib/types";

export function BackgroundField({ options, set }: { options: Options; set: SetOption }) {
  return (
    <>
      <div className="field">
        <label>Background mode</label>
        <div className="switcher">
          <button
            className={options.background === "original" ? "active" : ""}
            onClick={() => set("background", "original")}
          >
            Keep original
          </button>
          <button
            className={options.background === "solid" ? "active" : ""}
            onClick={() => set("background", "solid")}
          >
            Replace
          </button>
          <button
            className={options.background === "transparent" ? "active" : ""}
            onClick={() => set("background", "transparent")}
          >
            Remove
          </button>
        </div>
      </div>
      {options.background === "solid" && (
        <div className="field">
          <label>Choose background</label>
          <div className="colors">
            {BACKGROUNDS.map(({ color, name }) => (
              <button
                key={color}
                title={name}
                aria-label={`${name} background`}
                className={`color ${options.bg_color === color ? "chosen" : ""}`}
                style={{ background: color }}
                onClick={() => set("bg_color", color)}
              >
                {options.bg_color === color && <Check size={15} color={color === "#ffffff" ? "#111" : "#222"} />}
              </button>
            ))}
            {/* Colours are drawn in the browser, so dragging the picker costs nothing. */}
            <input
              aria-label="Custom background color"
              type="color"
              value={options.bg_color}
              onChange={(e) => set("bg_color", e.target.value)}
            />
          </div>
        </div>
      )}
      {options.background === "transparent" && (
        <p className="field-help">
          Transparent PNG download. Print sheets, JPG, Word and PDF use a white background.
        </p>
      )}
    </>
  );
}
