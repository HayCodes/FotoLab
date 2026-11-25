# Release 1 tone and detail finish refinement

13 November 2026

## Outcome

The existing deterministic finish now gives clearer facial definition and midtone separation in the two authorized portraits, with the most visible improvement in the softer male source. Eyes, lip texture, facial hair and clothing detail read more clearly. The female portrait improves more modestly; its existing highlights and warm edge fringe remain.

Kept the new finish after source/before/after inspection, regression testing and live export checks. No crop, facial geometry, alpha contour, physical output size, source file or export workflow was changed. No provider, dependency, service or feature was added.

## Demonstrated root causes

1. The default `_conservative_finish` only applied a restrained gamma change to dark/bright faces. It performed no detail sharpening or local-contrast enhancement. Many normally exposed faces were returned unchanged.
2. `ImageEnhance.Sharpness(...).enhance(1.0)` at the end of rendering is an identity operation. Consequently, default final-size output had no resampling-aware sharpness compensation.
3. Optional retouch used its own exposure, CLAHE, bilateral smoothing and mild unsharp processing after skin cleanup. This produced a different texture/contrast treatment from document mode rather than one predictable finish. The previous optional look could appear flatter or more processed in different facial regions.
4. The crop is resized once using Lanczos from the source to the existing print dimensions. There is no extra destructive source downscale in the render path. Standard 35 × 45 mm output remains 413 × 531 pixels; square output remains 600 × 600. Enlarging those files on screen can expose source softness and raster limits. The higher-resolution supplied reference is not evidence that missing fine detail can safely be reconstructed.

## Exact localized processing changes

Changes are confined to existing finishing functions and their call site in `backend/engine.py`:

- `_tune_face` now optionally applies the existing protected `_retouch_skin` cleanup, then calls the same common tone/detail finish in both modes. The duplicate finishing path, including its additional bilateral smoothing and CLAHE blend, is removed. Optional cleanup remains opt-in.
- The finish still runs after the single Lanczos resize, before alpha compositing. This tunes detail at the actual print-pixel scale and avoids sharpening a newly created subject/white-background boundary.
- Samples the face luminance median and 10th–90th percentile spread. Uses a smooth source-relative gamma down to 0.88 for underexposure, capped initially to 0.96–1.28 gain; bright faces above median 215 retain the small 1.025 gamma correction.
- Flat captures reduce the exposure lift and receive up to 18% median-centred tonal separation, limited to ±8 luminance levels. This retains the existing flat-face contrast regression instead of merely making flat faces brighter.
- Adds bounded micro-contrast from luminance minus a Gaussian base, sigma `max(2, face_width × 0.035)`, strength 0.22, maximum ±5 levels. The result is constrained to the 3 × 3 neighbourhood range of the base tone curve.
- Adds final-size detail sharpening: Gaussian sigma 0.65 pixels, threshold 0.7 luminance levels, strength 0.70, maximum ±5 levels. Neighbourhood extrema constrain overshoot.
- Exposure and midtone adjustment use a feathered face region. For replacement mode, finishing is restricted to the opaque foreground interior, with a two-pixel boundary guard and a soft finishing weight. This guard controls **where finishing is eligible**; the actual alpha image is never eroded or altered. Original-background mode uses a feathered head/torso detail region and does not load segmentation.
- Applies the finished luminance through a common RGB multiplier. This preserves source channel ratios apart from rounding, bounds the finishing correction to ±16 levels per channel, and caps gain to prevent highlight-channel clipping. The optional skin-cleanup stage still has its separately bounded existing colour treatment.
- No guessed white balance is imposed on skin or on the generated white background. These sources have no reliable neutral capture reference. Avoiding invented colour correction is preferable to forcing darker skin toward a preset hue or brightness.

## Development safeguards

An initial candidate failed the existing per-channel correction bound and a new monotonic-edge check. It also exposed that a low-contrast synthetic face needs tonal separation rather than a brightness lift. The implementation was corrected before acceptance: the broad illumination equalization was removed, neighbourhood constraints were added to micro-contrast, flat-image handling was retained, and the existing 16-level RGB bound was preserved. No failing candidate was accepted.

The old default test required RGB equality with a completely unretouched crop. That expectation conflicts with the requested visible tone/detail finish. It now verifies the unretouched crop path remains exactly equal, while the finished path retains the dark identifying mark's position and shape (greater than 90% overlap, centroid shift below half a pixel). Existing bounding/feature-location, optional mole/scar protection, colour cleanup, flat-face contrast and background-edge tests remain passing.

## Visual verification and evidence

Only the two already-authorized source portraits were used. Generated sixteen before/after configurations: two sources × two presets × original/white background × document/optional finish. Before images are exact saved outputs from the previous validated implementation. The baseline files were not regenerated using the changed finish.

Also generated four three-column boards using freshly captured **raw source crops**, the previous output and revised output. Their crop boxes match the previous verified crop coordinates exactly. Source SHA-256 hashes are unchanged, and all eight replacement-mode configurations have alpha pixels identical to the previous masks.

Observed in source/before/after views:

- Male portrait: clearer eyes, lip edges, facial-hair texture and shirt detail; visible cheek marks and natural skin unevenness remain. No obvious geometry displacement or introduced grey patches.
- Female portrait: modest improvement in eye, lip and lace detail without a skin-whitening shift. Original head angle, asymmetry and highlights remain. The existing warm/red boundary contamination remains; this change does not attempt to remove it.
- Optional retouch: shares the same detail finish and retains natural texture. No recurrence of the previous broad grey facial patches was observed in either source.
- Hair and visible ear boundaries remain in the same places. No missing anatomy is synthesized. Sharpening is intentionally suppressed on the soft alpha boundary, so the outer contour is not made artificially harsh.

Evidence under `output/finish-validation/`:

- `portrait-a-35x45-source-before-after.png` and `portrait-b-35x45-source-before-after.png`
- Corresponding `*-us-2x2-source-before-after.png` boards
- Four `*-facial-detail.png` boards with enlarged source/before/after facial regions
- Sixteen `*-comparison.png` boards and individual `*-before.png` / `*-after.png` files
- `source-geometry-checks.json`, `results.json`, `export-results.json`, `pdf-checks.json`
- Live API PNG/JPG/PDF/DOCX/sheet-PNG evidence for the eight replacement-mode configurations
- Scripts and test/type/build logs for reproducibility

All photographic evidence remains in the already-ignored local output folder.

## Automated and export verification

- **60 backend tests passed, 0 failed**, 12.411 seconds.
- Frontend TypeScript check: passed, exit 0.
- Frontend production build: passed, exit 0.
- Added three regressions: unchanged soft-alpha boundary pixels; stronger existing edge definition without moving the edge or producing ringing; no invented texture/large colour-ratio changes on uniform skin.
- Existing tests cover original-background independence from segmentation, permanent marks, optional cleanup, detection/segmentation failure handling, crop bounds, cache reuse and physical export layouts.
- **48 live HTTP requests passed**: PNG for all sixteen configurations; JPG, sheet PNG, PDF and DOCX additionally for all eight replacement-mode configurations.
- Live PNG outputs match the inspected after images pixel for pixel. Sheet PNG outputs match the same processed photos placed by the existing layout routine.
- All eight DOCX exports contain the exact processed photo pixels and the expected count of independent floating images.
- All eight PDF exports contain exact sheet-preview pixels on one 432 × 288-point (6 × 4-inch landscape) page.
- JPEG mean absolute channel error is 0.574–0.751 on the 0–255 scale, consistent with expected lossy encoding.
- The app's existing selected white-background preview was refreshed and became export-ready. Existing user framing settings were restored/preserved; they were not reset to the default comparison settings.

## Files changed

- `backend/engine.py`: common bounded finish, optional-cleanup sequencing and alpha-aware finishing eligibility.
- `tests/test_processing.py`: strengthened mark/crop verification and three finish regressions.
- `README.md`: accurate description of default/optional finishing.
- `FINISH_VALIDATION.md`: this verification record.

No frontend source, API contract, presets, layout or export implementation changed.

## Remaining limits

There are only two independent authorized source photographs. No broad claim of consistency across all skin tones, long hair, glasses, severe blur or varied cameras is justified. The pipeline enhances recorded detail; it cannot recover absent detail, correct motion blur perfectly, eliminate all JPEG/sensor noise or reproduce the supplied studio reference's lighting and resolution. Stronger detail can also make genuine skin texture or existing noise more apparent. The finish is deliberately bounded to avoid a crunchy appearance.

Warm source colour casts and the previously documented red hair/clothing fringe are not solved by this finish. There is no neutral colour target for calibrated white balance. Permanent-mark preservation remains heuristic for optional cleanup; the real-photo comparisons and synthetic tests are limited evidence, not a universal identity guarantee. Government acceptance, calibrated printing and physical cut accuracy have not been verified. Human review remains necessary.
