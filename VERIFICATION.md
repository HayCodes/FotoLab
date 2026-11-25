# Release 1 verification — 13 November 2026

## Initial problems

Default processing included cosmetic skin cleanup and geometric corrections that could alter distinguishing marks or posture. Original-background framing could depend on segmentation. Detection failures and uncertain framing did not provide sufficient structured review information. Preview, layout and export requests repeated expensive processing, and settings changes could leave stale results available for export. A representative photograph also exposed a small face-like clothing pattern being treated as a second face.

## Files modified

- `backend/engine.py`: conservative processing, detection safeguards, structured diagnostics, optional geometric/retouch settings and bounded memory reuse.
- `backend/main.py`: validated processing/export workflow, warning/error responses, shared processing cache and upload cleanup.
- `frontend/app/page.tsx`: safe defaults, optional natural retouch/framing controls, review warnings, preview/export consistency and cancellation.
- `frontend/app/globals.css`: framing and review presentation.
- `tests/test_engine.py`: align cosmetic expectations with the requested safe defaults while retaining existing coverage.
- `tests/test_processing.py`: targeted regression coverage.
- `README.md`: current behavior, controls, setup, privacy, checks and limitations.
- `VERIFICATION.md`: this verification record.

## Implemented behavior

Default processing preserves orientation and facial geometry, avoids cosmetic blemish removal and shoulder warping, and applies only conservative exposure correction. Natural retouch and limited, cross-checked straightening require explicit selection. Local contrast safeguards protect strong distinguishing marks during optional cleanup; no generative restoration is used.

Keep original does not initialize segmentation by default. Optional hair-aware framing degrades to a warned conservative crop if the model is unavailable. Background replacement requires a valid foreground mask and reports failure rather than silently substituting an unprocessed result.

Validation reports missing/multiple faces, low resolution, uncertain eyes, tilt/possible turned pose, head boundaries, original-background consistency and unreliable segmentation. Small unverified face-like patterns are warnings rather than definite additional people. Multiple credible faces and unusably small sources are rejected. Manual framing does not bypass detection validation.

Processed images and segmentation masks are reused in bounded process-local memory, with a three-minute expiry and active expiry timers. Copies and export formats reuse the processed photo. Changing photo settings disables exports until matching previews are ready and cancels stale export requests.

Existing size presets, background colours, comparison, image exports, PDF and individually editable DOCX images remain. The print sheet remains 6 × 4 inches landscape at 300 DPI (1800 × 1200 pixels). Exact 2 × 2-inch photographs use two copies; standard photographs use 4, 6 or 8 copies.

## Actual checks

- Backend: **53 tests passed, 0 failed**, final run 16.279 seconds.
- Frontend TypeScript check (`npm --prefix frontend run lint`): passed.
- Frontend production build (`npm --prefix frontend run build`): passed.
- Tests cover geometry and permanent-mark preservation, unavailable rembg in original mode, detection failures, segmentation failures, crop boundaries, cache bounds/expiry/concurrent reuse, preview/export reuse, structured API failures and export dimensions.
- Two authorized real source photographs were processed with original and white replacement backgrounds, including 600 × 600 square output. Both sources remained byte-for-byte unchanged; repeated cached output was identical. Four real-photo cases completed successfully, with review warnings retained.
- Browser checks verified optional corrections off by default, original-background preview, structured review messages, copy-count changes disabling stale exports, and the six-copy 1800 × 1200 print sheet. White replacement was also checked using the supplied portrait.

Real-photo evidence from this session is in `/tmp/passport-r1-verification/`, including `real-photo-results.json` and four processed previews. Temporary evidence may be removed by the operating system.

## Remaining limitations

Face/eye/profile detection and pixel head-boundary estimates are heuristic. Clothing can resemble a small face; hair/background boundaries and pose may remain uncertain. These cases need human review, and conservative framing can retain extra headroom. Segmentation can still struggle with fine hair or similar foreground/background colours. Optional retouch safeguards cannot semantically identify every scar or permanent mark, so document mode remains the default. Missing anatomy is never synthesized, and shoulder imbalance is flagged rather than automatically reshaped by default.

The cache is local to one server process, not shared across workers. It intentionally expires photos after three minutes. Browser previews remain until replaced/reset; temporary multipart uploads are closed after handling. No new service or provider was introduced. Government acceptance has not been verified and is not claimed.

## Subsequent visual validation

The source/output review found and corrected optional-retouch grey patches and overly loose replacement framing, and added bounded edge-spill cleanup. The backend suite now passes 57 tests. See `VISUAL_VALIDATION.md` for the current visual findings, actual export checks, comparison files and qualified readiness assessment; its current findings supersede the earlier 53-test snapshot above.
