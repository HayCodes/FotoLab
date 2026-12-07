"use client";

import { useState } from "react";
import { RefreshCw, UploadCloud } from "lucide-react";
import { PHOTO_INPUT_ID } from "@/lib/presets";

type Props = {
  file: File | null;
  original: string;
  preview: string;
  backdrop: string;
  status: string;
  onChoose: (file?: File) => void;
};

export function PreviewPanel({ file, original, preview, backdrop, status, onChoose }: Props) {
  const [dragging, setDragging] = useState(false);
  const [showOriginal, setShowOriginal] = useState(false);
  const src = showOriginal ? original : preview || original;
  const behind = showOriginal || !preview ? undefined : backdrop;
  const hold = (on: boolean) => () => setShowOriginal(on);

  return (
    <section className="preview-panel">
      <div className="panel-header">
        <h2>Photo preview</h2>
      </div>
      <div
        className={`preview-stage ${dragging ? "dragging" : ""}`}
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDragging(false);
          onChoose(e.dataTransfer.files[0]);
        }}
      >
        {file ? (
          <div className="image-area">
            <div className="photo-frame">
              {/* eslint-disable-next-line @next/next/no-img-element -- local blob URL */}
              <img
                src={src}
                alt="Passport photo preview"
                className={behind === "transparent" ? "see-through" : undefined}
                style={behind && behind !== "transparent" ? { background: behind } : undefined}
              />
            </div>
            {status && (
              <span className="processing">
                <RefreshCw size={14} className="spin" /> {status}
              </span>
            )}
            <div className="preview-controls">
              <button
                onMouseDown={hold(true)}
                onMouseUp={hold(false)}
                onMouseLeave={hold(false)}
                onTouchStart={hold(true)}
                onTouchEnd={hold(false)}
                onTouchCancel={hold(false)}
              >
                Hold to compare original
              </button>
              <label className="preview-button" htmlFor={PHOTO_INPUT_ID}>
                Replace photo
              </label>
            </div>
          </div>
        ) : (
          <div className="empty-state">
            <div className="upload-icon">
              <UploadCloud size={31} />
            </div>
            <h3>Your photo goes here</h3>
            <p>Upload a clear, front-facing portrait to start preparing your passport or ID photo.</p>
            <label className="primary-btn" htmlFor={PHOTO_INPUT_ID}>
              <UploadCloud size={17} /> Choose a photo
            </label>
            <small>JPG, PNG or WebP · Max 15 MB</small>
          </div>
        )}
      </div>
      <div className="preview-bottom">
        <div />
        {file && (
          <div className="filename">{file.name.length > 24 ? file.name.slice(0, 21) + "..." : file.name}</div>
        )}
      </div>
    </section>
  );
}
