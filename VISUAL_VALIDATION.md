# Release 1 visual quality validation

13 November 2026

## Readiness assessment

Release 1 is suitable for assisted photo preparation with a person reviewing the result before printing. This validation does **not** establish readiness for unattended official-passport approval. Two authorized portraits were compared against their actual sources, in both 35 × 45 mm and 2 × 2-inch formats. The checks exposed a real optional-retouch defect that automated tests had missed. That defect was corrected and the comparisons regenerated.

No facial geometry, ear visibility, head tilt or shoulder posture was changed to improve appearance. No original photograph was overwritten. No Git repository was initialized, and no commits or history changes were made.

## Repository hygiene

Expanded `.gitignore` to cover dependency directories, Python environments/caches, Next.js and other build outputs, coverage/log files, environment files and common credential/key formats, uploads, temporary directories, processed photos and export/verification folders. Photo formats and PDF/DOCX exports are excluded throughout the project. Example environment templates remain eligible for version control. The private evidence below is under ignored `output/visual-validation/`.

## Actual visual comparisons

Sources:

- Portrait A: local photo (not in repo), 2316 × 3088 pixels.
- Portrait B: local photo (not in repo), 1440 × 2560 pixels.

The four comparison boards show the actual source resized using the final crop, the reconstructed pre-refinement document-mode output, the final document-mode output, and the explicitly optional natural-retouch output. Uncropped source review copies are also included. The reconstructed baseline restores the previous exposure and crop decisions and bypasses the new soft-edge spill correction; it is labelled as a controlled baseline rather than an archived production response.

| Criterion | Observations from source/output comparisons |
| --- | --- |
| Facial identity and geometry | No obvious change to eye, nose, lip, jaw or head geometry in these examples. Natural asymmetry, facial hair and the male portrait's cheek marks remain visible. Original head tilt remains in the female portrait. This is a limited visual assessment, not biometric proof or a guarantee for other photographs. |
| Skin tone and texture | Initial optional retouch produced broad grey patches on both portraits, especially the female forehead and male cheeks. The corrected outputs remove that introduced patchwork. Natural unevenness and highlights remain; cosmetic removal of permanent features is not attempted. |
| White replacement | The visible source walls are removed and hair/visible ear contours are retained. Bounded soft-edge unmixing reduces some source-colour contamination without modifying alpha contours. A warm/red fringe remains visible around parts of the female hair and clothing. It is not claimed to be fully solved. |
| Exposure and colour | The interrupted-turn correction provides a modest lift to dark face pixels while retaining channel ratios in default mode. It does not force darker skin to a light target. Optional cleanup now uses a stable sampling mask and tightly bounded chromaticity changes. There is no colour chart or calibrated capture reference, so absolute colour accuracy is unverified. |
| Centring and proportions | The male baseline placed the head too small with excessive headroom in both sizes. Using the already-available foreground hair boundary produces a larger, better-centred head with visible hair and shoulders. The female crop changes little because its pixel boundary estimate was already close. Both formats remain within the actual source; missing anatomy is not generated. |
| Sharpness and artifacts | Final document-mode output retains source texture and softness. The introduced grey patchwork is absent in revised optional-retouch examples. No obviously invented facial detail or geometric seam was observed. Source blur, highlights and fine hair segmentation uncertainty remain. |
| Preview/export consistency | Live HTTP PNG and sheet-PNG responses match the locally inspected final photo and sheet pixels in all four cases. Embedded DOCX photo pixels and PDF sheet pixels match exactly. JPEG has small expected lossy differences, quantified below. |

## Demonstrated defects and localized corrections

1. **Background-aware crop was opt-in even when a valid foreground mask already existed.** A visible head boundary from replacement segmentation now guides the crop automatically. Keep original still does not require segmentation by default.
2. **Underexposed faces received almost no visible default correction.** Kept the interrupted-turn bounded luminance lift after visual comparison and regression testing. Default correction changes intensity without smoothing, chroma replacement or geometric edits.
3. **Optional retouch created grey facial patches.** Its sampling closure used a mask that was later changed by permanent-mark protection, while keeping the old denominator. Sampling now uses an immutable mask. Replaced broad Lab chroma averaging with restrained, bounded normalized-RGB colour cleanup. The existing colour-blotch regression still passes; a new test checks against large unwanted colour-ratio changes.
4. **Source colour remained in semitransparent replacement edges.** Added bounded background-colour unmixing only for soft edge pixels near known transparent source pixels. The correction leaves opaque pixels and the transparency mask unchanged. This improves some spill but does not eliminate all visible warm fringing.

Changes in this validation: `.gitignore`, `backend/engine.py`, `tests/test_processing.py`, `README.md`, `VISUAL_VALIDATION.md`, and the status note in `VERIFICATION.md`. No frontend or API architecture changes were needed.

## Export verification

Four real-photo cases were exported to JPG, PNG, PDF and DOCX. Twenty live API requests covered those formats plus sheet PNG, returning HTTP 200 with matching warning sets.

- Standard photos: 413 × 531 pixels at 300 DPI, nominal 35 × 45 mm. Raster rounding represents approximately 34.97 × 44.96 mm. This pre-existing subpixel rounding is disclosed rather than described as mathematically exact millimetre dimensions.
- Square photos: 600 × 600 pixels at 300 DPI, exactly 2 × 2 inches.
- Sheets: 1800 × 1200 pixels. PDF pages are 432 × 288 points, exactly 6 × 4 inches landscape.
- DOCX: one rendered landscape page in all four examples, with four standard or two square independent, unlocked floating pictures. Photo extents and page-relative positions were checked structurally. Each embedded PNG matches the processed photo exactly.
- Four PDF pages and four DOCX pages were rendered and visually inspected. No clipped or overlapping copies or extra pages were observed. Four standard copies use two top and two bottom with cutting gutters. Six/eight standard-copy arrangements remain covered by automated layout tests.
- PDF embedded sheet images and PNG images match the inspected sheet/photo exactly. PNG records approximately 300 DPI, subject to the format's pixels-per-metre rounding.
- Mean absolute JPEG channel error on the 0–255 scale: A standard 0.632; A square 0.543; B standard 0.725; B square 0.588. These differences are expected from JPEG compression.
- Source files remained byte-for-byte unchanged in all four cases.

## Automated checks

- Final backend suite: **57 passed, 0 failed**, 10.212 seconds.
- Frontend type check: passed.
- Frontend production build: passed.
- Four added regressions beyond the previous 53: dark-face exposure without a skin-tone target; automatic use of replacement hair boundaries; bounded optional-retouch colour changes; soft-edge spill cleanup without changing opaque pixels or the alpha mask.
- During development one existing colour-cleanup test failed when colour correction was removed entirely. The implementation was corrected to retain bounded colour cleanup; the existing test was retained and now passes.
- Existing Pillow deprecation warnings remain in older tests; they are not test failures.

## Evidence files

All paths below are relative to `output/visual-validation/`:

- `portrait-a-35x45-comparison.png`, `portrait-a-us-2x2-comparison.png`
- `portrait-b-35x45-comparison.png`, `portrait-b-us-2x2-comparison.png`
- `retouch-defect-comparison.png`: actual optional-retouch defect versus corrected output for both portraits.
- `edge-comparison.png`: enlarged female hair/ear boundary before and after the bounded spill correction.
- `portrait-*-source-review.png`: full-source review copies.
- Matching `*-before.png`, `*-after.png`, `*-source-matched.png`, `*-optional-retouch.png`, JPG/PNG/PDF/DOCX exports and rendered page images.
- `results.json`, `http-results.json`, `export-render-results.json`, `export-pixel-audit.json`: machine-readable checks.

## Outstanding limits

Only two portraits were visually tested. Fine hair, opaque colour spill, shadows, blur, compression damage and difficult poses are not fully recoverable by these conservative changes. Both ears cannot be revealed if the original pose hides one. Detection can confuse clothing with a small additional face and should remain a review warning. The female portrait still needs human review for head tilt and warm edge colour; taking a better-lit, front-facing source may be necessary. Optional retouch remains off by default and cannot semantically recognize every permanent mark. Physical printer scaling, paper handling, actual cut accuracy and government acceptance were not tested. Print at actual size and verify the destination authority's requirements.
