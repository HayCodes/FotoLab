import type { Options } from "./types";

export type Preset = {
  id: string;
  name: string;
  label: string;
  details: string;
  copyCounts: number[];
  /** Keeps the uploaded photo's size and shape; only the background changes. */
  keepsFrame?: boolean;
};

export const ORIGINAL_SIZE = "original";

export const PRESETS: Preset[] = [
  { id: "35x45", name: "35 × 45 mm", label: "Standard passport", details: "827 × 1063 px", copyCounts: [4, 6, 8] },
  { id: "us-2x2", name: "2 × 2 inches", label: "US passport", details: "1200 × 1200 px", copyCounts: [2] },
  { id: "1x1", name: "1 × 1 inch", label: "Square photo", details: "600 × 600 px", copyCounts: [1, 2, 3, 4, 5, 6, 7, 8] },
  { id: "40x60", name: "40 × 60 mm", label: "Portrait ID", details: "945 × 1417 px", copyCounts: [1, 2, 3] },
  { id: "uk", name: "35 × 45 mm", label: "UK passport", details: "827 × 1063 px", copyCounts: [4, 6, 8] },
  { id: "canada", name: "50 × 70 mm", label: "Canada passport", details: "1181 × 1654 px", copyCounts: [1, 2] },
  { id: "india", name: "2 × 2 inches", label: "India passport", details: "1200 × 1200 px", copyCounts: [2] },
  { id: "china", name: "33 × 48 mm", label: "China passport/visa", details: "780 × 1134 px", copyCounts: [1, 2, 3, 4, 5, 6, 7, 8] },
  {
    id: ORIGINAL_SIZE,
    name: "as uploaded",
    label: "Original size",
    details: "Same size and shape as your photo; only the background changes",
    copyCounts: [],
    keepsFrame: true,
  },
];

export const findPreset = (id: string) => PRESETS.find((p) => p.id === id) ?? PRESETS[0];

export const BACKGROUNDS = [
  { color: "#ffffff", name: "White" },
  { color: "#0000ff", name: "Blue" },
  { color: "#d32f2f", name: "Red" },
];

export const INITIAL_OPTIONS: Options = {
  preset: "35x45",
  background: "original",
  bg_color: "#ffffff",
  copies: 4,
  natural_retouch: true,
  framing_style: "balanced",
  straighten: true,
  shoulder_balance: true,
  refine_framing: false,
  zoom: 1,
  offset_x: 0,
  offset_y: 0,
};

// Notes about edits the app made on purpose; not problems for the user to act on.
export const NOTICE_CODES = new Set([
  "natural_retouch_enabled",
  "shoulders_levelled",
  "body_extended",
  "body_adjustment_enabled",
  "manual_framing",
  "optional_segmentation_unavailable",
]);

export const ACCEPTED_TYPES = ["image/jpeg", "image/png", "image/webp"];
export const MAX_UPLOAD_BYTES = 15 * 1024 * 1024;
export const PHOTO_INPUT_ID = "photo-input";
