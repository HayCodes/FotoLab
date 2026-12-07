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
            <ColorInput value={options.bg_color} onCommit={(c) => set("bg_color", c)} />
          </div>
        </div>
      )}
    </>
  );
}

/**
 * The native colour picker fires on every drag step; only the colour the user
 * settles on is sent for processing.
 */
function ColorInput({ value, onCommit }: { value: string; onCommit: (color: string) => void }) {
  return (
    <input
      key={value}
      aria-label="Custom background color"
      type="color"
      defaultValue={value}
      onBlur={(e) => e.target.value !== value && onCommit(e.target.value)}
      onChange={(e) => {
        const input = e.target;
        clearTimeout(Number(input.dataset.timer));
        input.dataset.timer = String(window.setTimeout(() => onCommit(input.value), 600));
      }}
    />
  );
}
