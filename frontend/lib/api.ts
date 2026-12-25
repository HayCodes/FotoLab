import type { ExportType, PhotoOptions, PhotoWarning, PreviewType } from "./types";

const API =
  process.env.NEXT_PUBLIC_API_URL ??
  (process.env.NODE_ENV === "production" ? "" : "http://localhost:8000");

export class ProcessingError extends Error {
  constructor(
    message: string,
    public warnings: PhotoWarning[] = [],
    public status = 0,
  ) {
    super(message);
  }
}

/** The server is busy with something a person is waiting for; try a prefetch later. */
export class ServerBusyError extends Error {}

async function failure(r: Response): Promise<ProcessingError> {
  let message = "Processing failed";
  let warnings: PhotoWarning[] = [];
  try {
    const { detail } = await r.json();
    if (typeof detail === "string") message = detail;
    else if (detail) {
      message = detail.message || message;
      warnings = Array.isArray(detail.warnings) ? detail.warnings : [];
    }
  } catch {}
  return new ProcessingError(message, warnings, r.status);
}

const RETRY_DELAYS = [1000, 2000, 4000, 8000];

/**
 * fetch that rides out short outages (a dropped connection, the server
 * restarting) by trying again, and explains the problem if they last.
 */
async function send(path: string, init: RequestInit, retry = true): Promise<Response> {
  for (let attempt = 0; ; attempt++) {
    try {
      const r = await fetch(`${API}${path}`, init);
      if (r.status !== 502 && r.status !== 504) return r;
    } catch (e) {
      if (init.signal?.aborted) throw e;
    }
    if (!retry || attempt >= RETRY_DELAYS.length) {
      throw new ProcessingError("We couldn't reach the server. Check your internet connection, then try again.");
    }
    await new Promise((resolve) => setTimeout(resolve, RETRY_DELAYS[attempt]));
    init.signal?.throwIfAborted();
  }
}

/** Sends the photo once; later requests refer to it by id. */
export async function uploadPhoto(file: File, signal?: AbortSignal): Promise<string> {
  const form = new FormData();
  form.append("photo", file);
  const r = await send("/api/upload", { method: "POST", body: form, signal });
  if (!r.ok) throw await failure(r);
  return (await r.json()).upload_id;
}

export type RenderResult = { blob: Blob; warnings: PhotoWarning[] };

export async function renderPhoto(
  uploadId: string,
  options: Partial<PhotoOptions>,
  exportType: ExportType | PreviewType,
  copies?: number,
  signal?: AbortSignal,
  purpose: "preview" | "download" | "prefetch" = "preview",
): Promise<RenderResult> {
  const form = new FormData();
  form.append("upload_id", uploadId);
  for (const [key, value] of Object.entries(options)) form.append(key, String(value));
  form.append("export", exportType);
  if (copies !== undefined) form.append("copies", String(copies));
  const init = {
    method: "POST",
    body: form,
    signal,
    // Lets the anonymous usage log tell adjustments apart from kept results.
    headers: { "X-Purpose": purpose },
  };
  const r = await send("/api/render", init, purpose !== "prefetch");
  if (!r.ok) throw await failure(r);
  if (r.status === 204) throw new ServerBusyError();
  let warnings: PhotoWarning[];
  try {
    warnings = JSON.parse(r.headers.get("X-Photo-Warnings") || "[]");
  } catch {
    warnings = [
      {
        code: "review_unavailable",
        severity: "warning",
        message: "Photo review information could not be read. Check the result manually.",
      },
    ];
  }
  return { blob: await r.blob(), warnings };
}

export const isExpiredUpload = (e: unknown) => e instanceof ProcessingError && e.status === 410;

/** Thumbs up/down on the current result; sends settings only, never the photo. */
export async function sendFeedback(uploadId: string, rating: 1 | -1, settings: Partial<PhotoOptions>) {
  await fetch(`${API}/api/feedback`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ upload_id: uploadId, rating, settings }),
  });
}
