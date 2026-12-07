"use client";

import { PHOTO_INPUT_ID } from "@/lib/presets";

export function PhotoInput({ onChoose }: { onChoose: (file?: File) => void }) {
  return (
    <input
      id={PHOTO_INPUT_ID}
      type="file"
      accept="image/jpeg,image/png,image/webp"
      hidden
      onChange={(e) => {
        onChoose(e.target.files?.[0]);
        e.target.value = "";
      }}
    />
  );
}
