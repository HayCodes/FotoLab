"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  isExpiredUpload,
  ProcessingError,
  renderPhoto,
  type RenderResult,
  sendFeedback,
  ServerBusyError,
  uploadPhoto,
} from "@/lib/api";
import { ACCEPTED_TYPES, findPreset, INITIAL_OPTIONS, MAX_UPLOAD_BYTES, PRESETS } from "@/lib/presets";
import type { ExportType, Options, PhotoOptions, PhotoWarning, SetOption } from "@/lib/types";

/** An object URL that is revoked when it is replaced or the component unmounts. */
function useObjectUrl() {
  const [url, setUrl] = useState("");
  const replace = useCallback((blob: Blob | null) => {
    setUrl((old) => {
      if (old) URL.revokeObjectURL(old);
      return blob ? URL.createObjectURL(blob) : "";
    });
  }, []);
  useEffect(() => () => replace(null), [replace]);
  return [url, replace] as const;
}

const DOWNLOAD_NAMES: Record<ExportType, string> = {
  png: "passport-studio.png",
  jpg: "passport-studio.jpg",
  "sheet-png": "passport-studio-4x6.png",
  "sheet-jpg": "passport-studio-4x6.jpg",
  docx: "passport-studio-4x6.docx",
  pdf: "passport-studio-4x6.pdf",
};

const message = (e: unknown, fallback: string) => (e instanceof Error ? e.message : fallback);
const aborted = (e: unknown) => e instanceof DOMException && e.name === "AbortError";

const MAX_REMEMBERED = 40; // previews are under ~150 KB each
const pause = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));
// Sliders fire continuously, so they wait for a short rest; other settings do not.
const withoutSliders = (key: string) => {
  const { zoom, offset_x, offset_y, ...rest } = JSON.parse(key || "{}"); // eslint-disable-line @typescript-eslint/no-unused-vars
  return JSON.stringify(rest);
};

/**
 * Owns the photo workflow: the photo is uploaded once, then each settings
 * change sends only the settings. The print sheet is only built when shown,
 * and changing the number of copies never reprocesses the photo. Every result
 * is remembered, and other sizes are fetched while nothing else is going on, so
 * switching size is usually instant.
 */
export function usePhotoStudio({ sheetVisible }: { sheetVisible: boolean }) {
  const [file, setFile] = useState<File | null>(null);
  const [uploadId, setUploadId] = useState("");
  const [options, setOptions] = useState<Options>(INITIAL_OPTIONS);
  const [original, setOriginal] = useObjectUrl();
  const [preview, setPreview] = useObjectUrl();
  const [sheet, setSheet] = useObjectUrl();
  const [previewKey, setPreviewKey] = useState("");
  const [sheetKey, setSheetKey] = useState("");
  const [warnings, setWarnings] = useState<PhotoWarning[]>([]);
  const [uploading, setUploading] = useState(false);
  const [rendering, setRendering] = useState(false);
  const [sheetBusy, setSheetBusy] = useState(false);
  const [downloading, setDownloading] = useState<ExportType | null>(null);
  const [error, setError] = useState("");
  // Bumped by "Try again" to repeat a failed upload or preview.
  const [attempt, setAttempt] = useState(0);
  const [failed, setFailed] = useState(false);

  const { copies, ...exportOptions } = options;
  // What the preview needs from the server. A replaced background is fetched
  // as a transparent cut-out and the colour is drawn behind it in the browser,
  // so picking a colour sends no request at all.
  // eslint-disable-next-line @typescript-eslint/no-unused-vars
  const { bg_color, ...previewOptions } = {
    ...exportOptions,
    background: exportOptions.background === "original" ? "original" : "transparent",
  } as PhotoOptions;
  // Strings, so effects re-run only when a relevant setting actually changes.
  const photoKey = JSON.stringify(previewOptions);
  const exportKey = JSON.stringify(exportOptions);
  const uploadRef = useRef({ file, uploadId });
  uploadRef.current = { file, uploadId };

  const remembered = useRef(new Map<string, RenderResult>());
  const lastKey = useRef("");
  const remember = useCallback((key: string, result: RenderResult) => {
    const all = remembered.current;
    all.set(key, result);
    if (all.size > MAX_REMEMBERED) all.delete(all.keys().next().value!);
  }, []);

  /** Runs a request; if the server has forgotten the upload, sends it again once. */
  const withUpload = useCallback(async <T,>(run: (id: string) => Promise<T>, signal: AbortSignal) => {
    try {
      return await run(uploadRef.current.uploadId);
    } catch (e) {
      const current = uploadRef.current.file;
      if (!isExpiredUpload(e) || !current) throw e;
      const id = await uploadPhoto(current, signal);
      uploadRef.current = { file: current, uploadId: id };
      setUploadId(id);
      return run(id);
    }
  }, []);

  const choose = useCallback(
    (f?: File) => {
      if (!f) return;
      if (!ACCEPTED_TYPES.includes(f.type)) return setError("Please select a JPG, PNG, or WebP image.");
      if (f.size > MAX_UPLOAD_BYTES) return setError("File exceeds the 15 MB limit.");
      remembered.current = new Map();
      setOriginal(f);
      setPreview(null);
      setSheet(null);
      setPreviewKey("");
      setSheetKey("");
      setWarnings([]);
      setError("");
      setFailed(false);
      setUploadId("");
      setOptions(INITIAL_OPTIONS);
      setFile(f);
    },
    [setOriginal, setPreview, setSheet],
  );

  const reset = useCallback(() => {
    remembered.current = new Map();
    setFile(null);
    setUploadId("");
    setOriginal(null);
    setPreview(null);
    setSheet(null);
    setPreviewKey("");
    setSheetKey("");
    setWarnings([]);
    setError("");
    setFailed(false);
    setOptions(INITIAL_OPTIONS);
  }, [setOriginal, setPreview, setSheet]);

  // 1. Upload the photo once per file.
  useEffect(() => {
    if (!file || uploadRef.current.uploadId) return;
    const abort = new AbortController();
    setUploading(true);
    uploadPhoto(file, abort.signal)
      .then(setUploadId)
      .catch((e) => {
        if (abort.signal.aborted || aborted(e)) return;
        setError(message(e, "Upload failed"));
        setFailed(true);
      })
      .finally(() => !abort.signal.aborted && setUploading(false));
    return () => abort.abort();
  }, [file, attempt]);

  // 2. Process the photo whenever a photo setting changes (not the copy count).
  useEffect(() => {
    if (!uploadId) return;
    const show = (result: RenderResult) => {
      setPreview(result.blob);
      setWarnings(result.warnings);
      setPreviewKey(photoKey);
    };
    const slidersOnly = lastKey.current !== photoKey && withoutSliders(lastKey.current) === withoutSliders(photoKey);
    lastKey.current = photoKey;
    setError("");
    setFailed(false);
    const known = remembered.current.get(photoKey);
    if (known) {
      setRendering(false);
      show(known);
      return;
    }
    const memory = remembered.current;
    const abort = new AbortController();
    setRendering(true);
    const timer = setTimeout(async () => {
      try {
        const result = await withUpload(
          (id) => renderPhoto(id, JSON.parse(photoKey), "preview", undefined, abort.signal),
          abort.signal,
        );
        if (abort.signal.aborted || memory !== remembered.current) return;
        remember(photoKey, result);
        show(result);
      } catch (e) {
        if (abort.signal.aborted || aborted(e)) return;
        // Never leave another size's result on screen under this size's name.
        setPreview(null);
        setPreviewKey("");
        setFailed(true);
        setError(message(e, "Image preview failed"));
        setWarnings(e instanceof ProcessingError ? e.warnings : []);
      } finally {
        if (!abort.signal.aborted) setRendering(false);
      }
    }, slidersOnly ? 300 : 0);
    return () => {
      clearTimeout(timer);
      abort.abort();
    };
  }, [uploadId, photoKey, attempt, withUpload, remember, setPreview]);

  // 3. Build the print sheet only while it is on screen and the photo is ready.
  const previewReady = !!uploadId && previewKey === photoKey;

  // Get the other sizes ready, one at a time, while the user looks at this one.
  // The server answers "busy" instead of delaying anything a person waits for.
  useEffect(() => {
    if (!previewReady) return;
    const abort = new AbortController();
    const memory = remembered.current;
    (async () => {
      await pause(700);
      const current = JSON.parse(photoKey);
      for (const { id: preset } of [...PRESETS].sort((a, b) => Number(!!b.keepsFrame) - Number(!!a.keepsFrame))) {
        const key = JSON.stringify({ ...current, preset });
        while (!abort.signal.aborted && !memory.has(key)) {
          if (document.hidden) {
            await pause(2000);
            continue;
          }
          try {
            remember(
              key,
              await renderPhoto(uploadId, JSON.parse(key), "preview", undefined, abort.signal, "prefetch"),
            );
          } catch (e) {
            if (abort.signal.aborted || isExpiredUpload(e)) return;
            if (!(e instanceof ServerBusyError)) break; // shown properly if the user picks this size
            await pause(2000);
          }
        }
        if (abort.signal.aborted) return;
      }
    })();
    return () => abort.abort();
  }, [previewReady, photoKey, uploadId, remember]);
  const wantedSheet = `${exportKey}|${copies}`;
  const keepsFrame = !!findPreset(options.preset).keepsFrame;
  useEffect(() => {
    if (keepsFrame || !sheetVisible || !previewReady || sheetKey === wantedSheet) return;
    const abort = new AbortController();
    setSheetBusy(true);
    withUpload(
      (id) => renderPhoto(id, JSON.parse(exportKey), "sheet-preview", copies, abort.signal),
      abort.signal,
    )
      .then((result) => {
        if (abort.signal.aborted) return;
        setSheet(result.blob);
        setSheetKey(wantedSheet);
      })
      .catch((e) => !abort.signal.aborted && !aborted(e) && setError(message(e, "Print layout failed")))
      .finally(() => !abort.signal.aborted && setSheetBusy(false));
    return () => abort.abort();
  }, [keepsFrame, sheetVisible, previewReady, sheetKey, wantedSheet, exportKey, copies, withUpload, setSheet]);

  const download = useCallback(
    async (format: ExportType) => {
      if (!previewReady || downloading) return;
      const abort = new AbortController();
      setDownloading(format);
      setError("");
      try {
        const { blob } = await withUpload(
          (id) => renderPhoto(id, JSON.parse(exportKey), format, copies, abort.signal, "download"),
          abort.signal,
        );
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        a.download = DOWNLOAD_NAMES[format];
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
      } catch (e) {
        setError(message(e, "Download failed"));
      } finally {
        setDownloading(null);
      }
    },
    [previewReady, downloading, withUpload, exportKey, copies],
  );

  // Thumbs up/down for the result currently shown; cleared when the result changes.
  const [rated, setRated] = useState<{ key: string; rating: 1 | -1 } | null>(null);
  const rating = rated?.key === exportKey ? rated.rating : null;
  const rate = useCallback(
    (value: 1 | -1) => {
      if (!uploadId) return;
      setRated({ key: exportKey, rating: value });
      sendFeedback(uploadId, value, JSON.parse(exportKey)).catch(() => {});
    },
    [uploadId, exportKey],
  );

  const set: SetOption = useCallback((key, value) => setOptions((p) => ({ ...p, [key]: value })), []);

  const setPreset = useCallback((id: string) => {
    setOptions((p) => {
      const counts = findPreset(id).copyCounts;
      return { ...p, preset: id, copies: counts.length && !counts.includes(p.copies) ? counts[0] : p.copies };
    });
  }, []);

  const resetFraming = useCallback(
    () =>
      setOptions((p) => ({
        ...p,
        zoom: 1,
        offset_x: 0,
        offset_y: 0,
        straighten: true,
        shoulder_balance: true,
        refine_framing: false,
      })),
    [],
  );

  return {
    file,
    options,
    original,
    preview,
    // Drawn behind the transparent cut-out in the preview.
    backdrop:
      options.background === "solid" ? options.bg_color : options.background === "transparent" ? "transparent" : "",
    sheet: sheetKey === wantedSheet ? sheet : "",
    warnings,
    error,
    busy: uploading || rendering,
    status: uploading ? "Uploading photo" : rendering ? "Updating preview" : "",
    sheetBusy: !keepsFrame && (sheetBusy || (sheetVisible && !!file && sheetKey !== wantedSheet)),
    keepsFrame,
    ready: previewReady && !rendering,
    downloading,
    rating,
    rate,
    choose,
    reset,
    set,
    setPreset,
    resetFraming,
    download,
    dismissError: () => setError(""),
    retry: failed
      ? () => {
          setError("");
          setFailed(false);
          setAttempt((n) => n + 1);
        }
      : undefined,
  };
}

export type PhotoStudio = ReturnType<typeof usePhotoStudio>;
