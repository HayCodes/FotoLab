from __future__ import annotations

import asyncio
import json
import os
import secrets
import time
from collections import OrderedDict
from threading import Lock
from time import monotonic
from typing import Annotated

from fastapi import BackgroundTasks, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

import usage_log
from engine import (ORIGINAL_FRAME, PRESETS, PhotoValidationError, at_uploaded_size, cached_photo, cached_render_photo, image_bytes,
                    load_photo, make_sheet, needs_cutout, on_background, pdf_bytes,
                    preview_bytes, word_bytes)

app = FastAPI(title="Passport Studio API", version="1.0.0")
# Browsers may call the API only from these sites. PASSPORT_CORS_ORIGINS adds
# more (comma-separated, e.g. "https://fotolab.vercel.app"); "*" allows any.
_extra = [o.strip().rstrip("/") for o in os.environ.get("PASSPORT_CORS_ORIGINS", "").split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"] if "*" in _extra else
                  ["http://localhost:3000", "http://127.0.0.1:3000",
                   "http://localhost:3001", "http://127.0.0.1:3001", *_extra],
    allow_methods=["GET", "POST"], allow_headers=["*"],
    expose_headers=["X-Shoulder-Status", "X-Photo-Warnings"],
)

@app.get("/")
def root():
    return {"service": "Passport Studio API", "docs": "/docs", "health": "/api/health"}


@app.get("/api/health")
def health():
    return {"status": "ok"}

@app.get("/api/presets")
def presets():
    return {slug: vars(p) for slug, p in PRESETS.items()}


# Uploaded photos are kept briefly so each settings change sends only the
# settings, not the whole photo again.
_UPLOAD_TTL = 30 * 60
_UPLOAD_LIMIT = 64 * 1024 * 1024
_UPLOADS: OrderedDict[str, tuple[float, bytes]] = OrderedDict()
_UPLOADS_LOCK = Lock()


def _store_upload(raw: bytes) -> str:
    upload_id = secrets.token_urlsafe(16)
    with _UPLOADS_LOCK:
        now = monotonic()
        for key in [k for k, (t, _) in _UPLOADS.items() if t <= now]:
            del _UPLOADS[key]
        _UPLOADS[upload_id] = (now + _UPLOAD_TTL, raw)
        while sum(len(v) for _, v in _UPLOADS.values()) > _UPLOAD_LIMIT:
            _UPLOADS.popitem(last=False)
    return upload_id


def _get_upload(upload_id: str) -> bytes:
    with _UPLOADS_LOCK:
        entry = _UPLOADS.get(upload_id)
        if entry is None or entry[0] <= monotonic():
            _UPLOADS.pop(upload_id, None)
            raise HTTPException(status_code=410, detail="The uploaded photo has expired. Upload it again.")
        _UPLOADS[upload_id] = (monotonic() + _UPLOAD_TTL, entry[1])
        _UPLOADS.move_to_end(upload_id)
        return entry[1]


async def _read_photo(photo: UploadFile) -> bytes:
    raw = await photo.read(15 * 1024 * 1024 + 1)
    await photo.close()
    if len(raw) > 15 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="File exceeds the 15 MB limit.")
    return raw


@app.post("/api/upload")
async def upload(photo: Annotated[UploadFile, File()]):
    raw = await _read_photo(photo)
    try:
        await run_in_threadpool(load_photo, raw)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"upload_id": _store_upload(raw)}


_PREPARED: set[str] = set()


def _first_preview(upload_id: str) -> bool:
    with _UPLOADS_LOCK:
        if upload_id in _PREPARED:
            return False
        _PREPARED.intersection_update(_UPLOADS)
        _PREPARED.add(upload_id)
        return True


# Renders wait here rather than in a thread, so one the browser has given up on
# is dropped instead of being processed for nobody. Cut-outs and plain renders
# queue separately (see the locks in engine.py).
_CUTOUT_SLOT = asyncio.Lock()
_PLAIN_SLOT = asyncio.Lock()


async def _process(raw: bytes, options: dict, request: Request | None = None, only_if_idle: bool = False):
    """The processed photo and its report; None if nobody is waiting for it any more."""
    done = await run_in_threadpool(cached_photo, raw, **options)
    if done is not None:
        return done
    if only_if_idle and (_CUTOUT_SLOT.locked() or _PLAIN_SLOT.locked()):
        return None
    slot = _CUTOUT_SLOT if needs_cutout(options) else _PLAIN_SLOT
    while slot.locked():
        if request is not None and await request.is_disconnected():
            return None
        await asyncio.sleep(.05)
    async with slot:
        if request is not None and await request.is_disconnected():
            return None
        return await run_in_threadpool(cached_render_photo, raw, **options)


async def _prepare_background(raw: bytes, options: dict) -> None:
    # Cutting out the person is the slowest step, so it is done ahead of time
    # while the user looks at the first preview.
    try:
        await _process(raw, _cutout_options(options))
    except Exception:
        pass


def _cutout_options(options: dict) -> dict:
    # Every background colour shares one cut-out; the colour goes on afterwards.
    return {**options, "background": "transparent", "bg_color": "#ffffff"}


class Feedback(BaseModel):
    upload_id: str
    rating: int  # 1 = looks good, -1 = not right
    settings: dict = {}


@app.post("/api/feedback")
def feedback(body: Feedback):
    if body.rating not in (1, -1):
        raise HTTPException(status_code=400, detail="rating must be 1 or -1")
    usage_log.record("feedback", body.upload_id, body.settings, rating=body.rating)
    return {"ok": True}


def export_photo(photo, kind, copies, spacing_mm, margin_mm):
    if kind == "preview":
        return preview_bytes(photo), "image/webp"
    if kind != "png":
        photo = on_background(photo, "#ffffff")  # only PNG keeps transparency
    if kind in {"png", "jpg"}:
        return image_bytes(photo, kind), "image/png" if kind == "png" else "image/jpeg"
    if kind == "docx":
        return word_bytes(photo, copies=copies, spacing_mm=spacing_mm, margin_mm=margin_mm), "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    sheet, _ = make_sheet(photo, copies=copies, spacing_mm=spacing_mm, margin_mm=margin_mm)
    if kind == "sheet-preview":
        return preview_bytes(sheet), "image/webp"
    if kind == "pdf":
        return pdf_bytes(sheet), "application/pdf"
    if kind in {"sheet-png", "sheet-jpg"}:
        fmt = kind.removeprefix("sheet-")
        return image_bytes(sheet, fmt), "image/png" if fmt == "png" else "image/jpeg"
    raise ValueError("Unknown export format")


@app.post("/api/render")
async def render(
    photo: Annotated[UploadFile | None, File()] = None,
    upload_id: Annotated[str | None, Form()] = None,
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
    request: Request = None,
    background_tasks: BackgroundTasks = None,
):
    try:
        if export not in {"preview", "png", "jpg", "sheet-preview", "sheet-png", "sheet-jpg", "docx", "pdf"}:
            raise ValueError("Unknown export format")
        if preset == ORIGINAL_FRAME and export not in {"preview", "png", "jpg"}:
            raise ValueError("Print layouts need a photo size. Choose a size, or download the photo as PNG or JPG.")
        if upload_id:
            raw = _get_upload(upload_id)
        elif photo is not None:
            raw = await _read_photo(photo)
        else:
            raise ValueError("Send a photo or an upload_id")
        options = dict(preset=preset, background=background, bg_color=bg_color,
                       brightness=brightness, contrast=contrast, sharpness=sharpness,
                       zoom=zoom, offset_x=offset_x, offset_y=offset_y,
                       face_centered=face_centered, natural_retouch=natural_retouch, framing_style=framing_style,
                       straighten=straighten, shoulder_balance=shoulder_balance,
                       refine_framing=refine_framing)
        purpose = request.headers.get("X-Purpose") if request is not None else None
        started = time.monotonic()
        wanted = _cutout_options(options) if background in {"solid", "transparent"} else options
        # "prefetch" is the browser getting other sizes ready while nothing else is
        # going on; it never competes with something a person is waiting for.
        result = await _process(raw, wanted, request, only_if_idle=purpose == "prefetch")
        if result is None:
            return Response(status_code=204)
        image, report = result
        if preset == ORIGINAL_FRAME and export in {"png", "jpg"}:
            image = await run_in_threadpool(at_uploaded_size, raw, image)
        if background == "solid":
            image = await run_in_threadpool(on_background, image, bg_color)
        data, media = await run_in_threadpool(export_photo, image, export, copies, spacing_mm, margin_mm)
        # Previews are what people look at while adjusting; downloads are what they kept.
        if purpose != "prefetch":
            usage_log.record("download" if purpose == "download" else "preview",
                             upload_id, options, export=export, report=report,
                             ms=round((time.monotonic() - started) * 1000))
        if upload_id and background == "original" and export in {"preview", "png"} and background_tasks is not None and _first_preview(upload_id):
            background_tasks.add_task(_prepare_background, raw, options)
        return Response(data, media_type=media, headers={
            "Cache-Control": "no-store",
            "X-Shoulder-Status": report.get("shoulders", "not-adjusted"),
            "X-Photo-Warnings": json.dumps(report.get("warnings", []), ensure_ascii=True, separators=(",", ":")),
        })
    except PhotoValidationError as exc:
        if purpose != "prefetch":
            usage_log.record("failed", upload_id, options, export=export, report={"warnings": exc.warnings})
        raise HTTPException(status_code=422, detail={"message": str(exc), "warnings": exc.warnings}) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail={"message": str(exc), "warnings": [
            {"code": "processing_unavailable", "severity": "error", "message": str(exc)}
        ]}) from exc
    finally:
        if photo is not None:
            await photo.close()

