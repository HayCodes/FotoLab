# Release 1 targeted quality review

13 November 2026

## Decision

Keep the existing processing implementation. The remaining warm/red fringe is observable, but a stronger correction did not show a sufficiently clear visual benefit at hair, ear and lace boundaries. The trial was run through a temporary in-memory wrapper only and was not applied to production code. No revert of application code was necessary. No new features, dependencies, services, workflows or architectural changes were introduced.

The current implementation remains the safer of the two settings compared in this review. This is not a claim that the remaining fringe is solved or that the application is fully validated for unattended passport processing.

## Evidence and root cause

Used only the two previously authorized source photographs:

- Portrait A: `Untitled design.png`, warm ambient light, short textured hair, black shirt, pale curtain background.
- Portrait B: `WhatsApp Image 2026-11-10 at 01.13.34.jpeg`, uneven lighting, closely cropped hair, light lace clothing, red background and tilted head.

Compared both 35 × 45 mm and 2 × 2-inch outputs. Captured the actual resized source pixels immediately before white-background compositing, the unchanged alpha mask, a plain white composite, the current bounded correction and a stronger trial.

The fringe's red/warm colour is already present in the source-coloured boundary pixels. The segmentation's semitransparent edge retains some of that source/background mixture. Neutral-white compositing cannot introduce a red channel difference: before clipping/rounding, its red-minus-green difference is the source difference multiplied by alpha. It can make a previously inconspicuous coloured boundary more visible against white.

The evidence therefore supports **source-colour contamination retained in the soft segmentation boundary**, rather than white-background blending generating new red colour. Warm tones also exist in source hair/skin. Without a neutral capture reference or a true foreground matte, these photographs cannot reliably distinguish actual warm lighting/reflection from every misclassified background pixel. Removing all warm colour would risk changing real hair, skin or clothing.

A diagnostic four-pixel inward contour band found 3,903 warm pixels in portrait B's standard crop, with 3,847 below alpha 250. These are threshold-based pixel counts, not semantic labels or proof that each pixel is unwanted background. The full measurements and source hashes are in `output/targeted-validation/edge-analysis.json`.

## Trial and rejection

The only trial doubled the maximum per-channel soft-edge unmixing correction from 32 to 64 intensity levels. All other logic, opacity contours, crop, retouching and source files remained identical. No erosion or reconstruction was attempted.

Compared the current and trial outputs at full-photo scale and enlarged hair, ear and lace-shoulder patches. The stronger correction changed 2,208 pixels in portrait B's standard output, all outside the opaque alpha >= 250 region, but the visible fringe remained. The enlarged comparison did not establish a sufficiently clear improvement to justify adopting the stronger setting. It also cannot establish perfect fine-strand preservation from these relatively soft source images. The trial was rejected under the feature freeze.

See `output/targeted-validation/edge-detail-trial.png` and the four `*-edge-diagnosis.png` boards. These show a rejected candidate, not a newly deployed correction. There are no adopted visual corrections in this review, so no claimed production before/after improvement.

## Visual regression

Reviewed sixteen configurations: two actual source photographs × two sizes × original/white background × document/optional retouch mode. These are configurations of two photographs, not sixteen independent test photographs.

- Default document mode remained restrained; natural asymmetry, head angle, facial hair and visible cheek marks were retained in the comparisons.
- Optional retouch did not reintroduce the previously observed grey facial patches in either portrait. No obvious new facial reshaping or disappearance of visible distinguishing marks was observed. Automated mark-preservation checks also pass; this is not a general identity guarantee.
- For eight original-background configurations, the segmentation entry point was replaced by a function that raises immediately if called. All eight completed, confirming no segmentation dependency in default original-background processing, including optional retouch.
- Both presets retained visible hair within the source boundaries. The original-background male crop remains looser than its mask-aware replacement crop; it is a conservative fallback, not evidence of accurate universal framing. Head/shoulder tilt and an ear hidden by pose were not reconstructed or reshaped.
- Source SHA-256 hashes were unchanged after processing.

The four `*-regression.png` boards compare original/white background and default/optional retouch. The `*-source-crop.png`, `*-alpha.png`, `*-current.png`, `*-candidate-64.png` and original-background outputs preserve the individual evidence images.

## Existing behavior and export checks

- Repeated twenty live API requests covering PNG, JPG, sheet PNG, PDF and DOCX across both portraits and both presets. All returned HTTP 200.
- Live PNG and sheet-PNG pixels matched the previously inspected photo/sheet exports exactly. Independently compared all four newly generated current document-mode images against the prior verified export images: all were pixel-identical.
- Existing automated checks cover image dimensions, 6 × 4-inch landscape sheets, 4/6/8 standard copies, two exact 2-inch copies, editable independent DOCX anchors, format reuse and cache reuse. Frontend preview/export guards were unchanged; type and build checks passed.
- No processing/export code was modified. Prior PDF/DOCX rendered-page evidence remains applicable because the current photo pixels are identical. This review did not newly render those documents or physically print a sheet; it repeated the live API checks and preserved the distinction.

Machine-readable evidence is in `http-results.json`, `consistency-summary.json` and `edge-analysis.json` under `output/targeted-validation/`. The temporary review script is retained there for reproducibility, outside the application implementation.

## Automated verification

- Backend: **57 passed, 0 failed**, 25.113 seconds.
- Frontend type check: passed, exit 0.
- Frontend production build: passed, exit 0.
- Existing tests for mark preservation, conservative defaults, original-mode model independence, detection/model failures, cropping bounds, alpha/opaque-pixel safeguards, cache reuse and exports remain passing.
- Old Pillow deprecation notices remain non-failing warnings.

Logs are preserved in `output/targeted-validation/`. The only maintained project change in this review is this report; diagnostic images, measurements and the temporary script are in the already-ignored output folder.

## Limits and stopping point

There are only two authorized independent source photographs available for this review. They provide two lighting/background conditions, two short-hair appearances, black and light lace clothing, and different head positioning. Long hair, glasses, additional skin tones, other clothing colours, backlighting and complex backgrounds were not tested. The supplied edited `passport.png` reference was not counted as another independent source or used as a colour ground truth.

Residual warm fringing, source softness, uneven lighting and unsuitable poses remain. Stronger automatic colour removal would require assumptions about real subject colours that these inputs do not justify. The existing conservative implementation is retained, and refinement stops here. Human review and, where necessary, a better source photograph remain required.
