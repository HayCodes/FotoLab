from __future__ import annotations

import json
from typing import Annotated

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool
from engine import (PRESETS, PhotoValidationError, cached_render_photo, image_bytes,
                    make_sheet, pdf_bytes, word_bytes)

app = FastAPI(title="Passport Studio API", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://127.0.0.1:3000",
                   "http://localhost:3001", "http://127.0.0.1:3001",
                   *[o.strip() for o in __import__("os").environ.get("PASSPORT_CORS_ORIGINS", "").split(",") if o.strip()]],
    allow_methods=["GET", "POST"], allow_headers=["*"],
    expose_headers=["X-Shoulder-Status", "X-Photo-Warnings"],
)

@app.get("/api/health")
def health():
    return {"status": "ok"}

@app.get("/api/presets")
def presets():
    return {slug: vars(p) for slug, p in PRESETS.items()}


def export_photo(photo, kind, copies, spacing_mm, margin_mm):
    if kind in {"png", "jpg"}:
        return image_bytes(photo, kind), "image/png" if kind == "png" else "image/jpeg"
    if kind == "docx":
        return word_bytes(photo, copies=copies, spacing_mm=spacing_mm, margin_mm=margin_mm), "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    sheet, _ = make_sheet(photo, copies=copies, spacing_mm=spacing_mm, margin_mm=margin_mm)
    if kind == "pdf":
        return pdf_bytes(sheet), "application/pdf"
    if kind in {"sheet-png", "sheet-jpg"}:
        fmt = kind.removeprefix("sheet-")
        return image_bytes(sheet, fmt), "image/png" if fmt == "png" else "image/jpeg"
    raise ValueError("Unknown export format")


@app.post("/api/render")
async def render(
    photo: Annotated[UploadFile, File()],
    preset: Annotated[str, Form()] = "35x45",
    background: Annotated[str, Form()] = "original",
    bg_color: Annotated[str, Form()] = "#ffffff",
    brightness: Annotated[float, Form()] = 1.0,
    contrast: Annotated[float, Form()] = 1.0,
    sharpness: Annotated[float, Form()] = 1.0,
    zoom: Annotated[float, Form()] = 1.0,
    offset_x: Annotated[float, Form()] = 0.0,
    offset_y: Annotated[float, Form()] = 0.0,
    face_centered: Annotated[bool, Form()] = True,
    natural_retouch: Annotated[bool, Form()] = True,
    straighten: Annotated[bool, Form()] = True,
    shoulder_balance: Annotated[bool, Form()] = True,
    refine_framing: Annotated[bool, Form()] = False,
    framing_style: Annotated[str, Form()] = "balanced",
    export: Annotated[str, Form()] = "png",
    copies: Annotated[int | None, Form()] = None,
    margin_mm: Annotated[float, Form()] = 0,
    spacing_mm: Annotated[float, Form()] = 0,
):
    try:
        if export not in {"png", "jpg", "sheet-png", "sheet-jpg", "docx", "pdf"}:
            raise ValueError("Unknown export format")
        raw = await photo.read(15 * 1024 * 1024 + 1)
        options = dict(preset=preset, background=background, bg_color=bg_color,
                       brightness=brightness, contrast=contrast, sharpness=sharpness,
                       zoom=zoom, offset_x=offset_x, offset_y=offset_y,
                       face_centered=face_centered, natural_retouch=natural_retouch, framing_style=framing_style,
                       straighten=straighten, shoulder_balance=shoulder_balance,
                       refine_framing=refine_framing)
        # Model work is reused across formats and runs off the async request loop.
        image, report = await run_in_threadpool(cached_render_photo, raw, **options)
        data, media = await run_in_threadpool(export_photo, image, export, copies, spacing_mm, margin_mm)
        return Response(data, media_type=media, headers={
            "Cache-Control": "no-store",
            "X-Shoulder-Status": report.get("shoulders", "not-adjusted"),
            "X-Photo-Warnings": json.dumps(report.get("warnings", []), ensure_ascii=True, separators=(",", ":")),
        })
    except PhotoValidationError as exc:
        raise HTTPException(status_code=422, detail={"message": str(exc), "warnings": exc.warnings}) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail={"message": str(exc), "warnings": [
            {"code": "processing_unavailable", "severity": "error", "message": str(exc)}
        ]}) from exc
    finally:
        await photo.close()


# The website (static export of frontend/) is served from the same origin when
# present, as in the Cloud Run container. API routes above take precedence.
_STATIC = __import__("os").environ.get("PASSPORT_STATIC_DIR", __import__("os").path.join(__import__("os").path.dirname(__file__), "static"))
if __import__("os").path.isdir(_STATIC):
    from fastapi.staticfiles import StaticFiles
    app.mount("/", StaticFiles(directory=_STATIC, html=True), name="site")
