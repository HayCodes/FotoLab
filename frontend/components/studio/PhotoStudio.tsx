"use client";

import { useState } from "react";
import { RefreshCw } from "lucide-react";
import { usePhotoStudio } from "@/hooks/usePhotoStudio";
import { EditorPanel, type EditorTab } from "./EditorPanel";
import { ErrorBanner } from "./ErrorBanner";
import { ExportSection } from "./ExportSection";
import { FeedbackBar } from "./FeedbackBar";
import { PhotoInput } from "./PhotoInput";
import { PreviewPanel } from "./PreviewPanel";
import { ReviewNotes } from "./ReviewNotes";

/** The interactive part of the page; everything around it is server-rendered. */
export function PhotoStudio({ title }: { title: React.ReactNode }) {
  const [tab, setTab] = useState<EditorTab>("edit");
  const studio = usePhotoStudio({ sheetVisible: tab === "print" });

  return (
    <>
      <div className="page-header">
        <div>{title}</div>
        <button className="outline-btn" onClick={studio.reset}>
          <RefreshCw size={16} /> Start over
        </button>
      </div>
      <div className="workspace">
        <PreviewPanel
          file={studio.file}
          original={studio.original}
          preview={studio.preview}
          backdrop={studio.backdrop}
          status={studio.status}
          onChoose={studio.choose}
        />
        <EditorPanel studio={studio} tab={tab} onTab={setTab} />
      </div>
      {studio.ready && <FeedbackBar rating={studio.rating} onRate={studio.rate} />}
      {/* Passport rule checks do not apply when the photo keeps its own size. */}
      {!studio.keepsFrame && <ReviewNotes warnings={studio.warnings} />}
      <ErrorBanner message={studio.error} onDismiss={studio.dismissError} onRetry={studio.retry} />
      <ExportSection
        enabled={studio.ready && !studio.error}
        singleOnly={studio.keepsFrame}
        downloading={studio.downloading}
        onDownload={studio.download}
      />
      <PhotoInput onChoose={studio.choose} />
    </>
  );
}
