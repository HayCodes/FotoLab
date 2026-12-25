/** Small WebP copies for the screen; downloads use ExportType. */
export type PreviewType = "preview" | "sheet-preview";

export type ExportType = "png" | "jpg" | "sheet-png" | "sheet-jpg" | "docx" | "pdf";

/** Settings that change the processed photograph itself. */
export type PhotoOptions = {
  preset: string;
  /** "transparent" removes the background; "solid" puts bg_color behind the person. */
  background: "original" | "solid" | "transparent";
  bg_color: string;
  natural_retouch: boolean;
  framing_style: "balanced" | "strict";
  straighten: boolean;
  shoulder_balance: boolean;
  refine_framing: boolean;
  zoom: number;
  offset_x: number;
  offset_y: number;
};

/** Photo settings plus print layout settings. */
export type Options = PhotoOptions & { copies: number };

export type PhotoWarning = {
  code: string;
  severity: "warning" | "error";
  message: string;
};

export type SetOption = <K extends keyof Options>(key: K, value: Options[K]) => void;
