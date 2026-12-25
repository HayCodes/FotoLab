# Passport Studio — Release 1

A local Next.js and FastAPI app for preparing portrait photos and exact-size print sheets. It processes original pixels without generative face reconstruction. It does not certify government compliance.

## Run locally

Python 3.11+ (3.12 recommended) and Node.js 20+ are required. From the project folder:

```bash
./start.sh
```

The first run creates the Python environment and installs the web packages. Then open http://localhost:3000. Ctrl-C stops both servers.

To run the parts separately: `cd backend && .venv/bin/uvicorn main:app --port 8000`, and `npm --prefix frontend run dev`.

## Photos that need a retake

These are reported as errors (in red) in Photo review:

- black-and-white photos (passport photos must be in colour);
- eyes not visible, such as sunglasses or tinted lenses;
- a face too dark to show its features (strong backlight).

Small sources get a warning with their pixels per inch at print size (below 250 PPI prints soft) and the photo height that would print sharply. Enlarged crops get a mild sharpening pass.

## Identity-preserving defaults

- Document-photo processing preserves the original orientation and posture. Automatic straightening and shoulder warping are disabled by default.
- Default finishing applies bounded luminance exposure, midtone separation and final-resolution detail sharpening. It preserves RGB ratios, does not remove spots or smooth skin, and never reconstructs features. Neighbourhood limits suppress sharpening overshoot; soft segmentation boundaries are excluded from finishing so the alpha contour and spill treatment remain unchanged. Flat captures receive contrast rather than a large brightness increase. Each finishing pass limits its RGB correction to 16 levels per channel.
- Optional natural retouch is explicitly opt-in. It applies restrained protected skin-noise/colour cleanup before the same shared tone/detail finish; strong local marks are excluded to protect moles and scars. Its heuristics cannot identify every permanent distinguishing feature, so review the result and the document authority’s editing rules.
- Optional straightening requires agreement between eye-line estimates at two scales and only considers moderate tilt. Uncertain or excessive estimates retain the original angle and generate review warnings.
- The API retains an explicit `shoulder_balance` option for non-default creative use, with protected facial geometry and a review warning. The document-photo interface does not enable it.
- There is no facial similarity score, face regeneration, face replacement, missing-anatomy synthesis, or compliance claim.

## Framing and background

Sizes: 35 × 45 mm (ICAO/Schengen), US 2 × 2 in, 1 × 1 in, 40 × 60 mm, and country presets for the UK (35 × 45 mm, head 29–34 mm), Canada (50 × 70 mm, head 31–36 mm), India (2 × 2 in, head 25–35 mm) and China (33 × 48 mm, head 28–33 mm). Both framing styles keep the head inside each size's official range; check the current rules for your country before printing, including background colour (the UK asks for light grey or cream).

Uploads support JPG, PNG and WebP, up to 15 MB and 30 megapixels, with EXIF orientation applied. Crops stay within the uploaded image, preserve aspect ratio and reserve estimated space for the head; they never invent hair, ears, face or neck. One exception, with replacement backgrounds only: when the photo ends too close to the shoulders for the size (common with tall formats like 40 × 60 or square sources), the clothing is continued downward from a band well below the chin (texture tiled from the existing shirt, body edges following their own slope) so the head can sit at the standard height. When the photo is too narrow, shoulders that reach the side edges are continued outward along the shoulder line; nothing is added beside the head. Where a size has an eye-line range (US 2 × 2, 1 × 1), the crop is nudged vertically so the eyes land inside it, keeping at least 6% above the crown. A `body_extended` review note is shown; manual zoom or vertical offset turns this off. A clear pixel-based head/background transition can improve headroom without loading an image model; ambiguous boundaries fall back conservatively and trigger review warnings. Simple optional zoom and position controls retain the protected head region.

Keep original works without rembg or its model. Hair-aware framing is optional for Keep original and falls back with a warning if unavailable. Background replacement explicitly requires successful segmentation and automatically uses its available hair boundary for framing. Soft replacement edges receive bounded source-background spill correction without changing the transparency contour. White, normal blue (#0000FF), red and a custom colour picker are available.

`rembg[cpu]` is included in the backend requirements. Its lightweight U2Net model downloads on first use, then is reused locally. Empty, full-frame, wrong-size or failed masks are rejected rather than silently returning the original photo as a replacement. Uncertain edges and disconnected foreground regions generate review warnings.

## Face geometry and pose (R2)

MediaPipe Face Landmarker (478 points, model in `backend/models/face_landmarker.task`) measures eye line, chin, face width and head yaw/pitch/roll; Haar detection remains as fallback. By default the API and UI:

- level head tilt (roll, 0.8–20°) by rigidly rotating the whole photo around the eye midpoint, then re-measuring;
- level shoulders on replaced backgrounds by moving the torso only, with head pixels copied bit-for-bit;
- warn when the head is turned (yaw > 4°, or one cheek over 15% wider) or the chin is raised (pitch below −6°) or lowered (pitch above 12°), measured with the face centred so its place in the photo does not matter. These are not corrected: doing so would require inventing hidden facial detail, which breaks facial integrity and passport editing rules.

`mediapipe` needs `opencv-python-headless` only; if pip pulls in `opencv-contrib-python`, uninstall it so a single OpenCV build remains.

## Studio look (R2 default)

Defaults match a professional studio passport result while keeping the original face:

- **Studio framing:** head at the low end of each size's official range (e.g. ≈32.4 mm on 35 × 45), leaving the most shoulders. Select *Strict* to centre the head in the range.
- **Glare-only skin pass:** runs at source resolution inside the landmark face outline. 45% of the shine and sweat glare is replaced (the rest stays as natural sheen that carries the face's form) by the surrounding skin tone, with the pixel's own fine texture kept. Eyes, brows, lips, the lower nose, moles and scars are untouched. Skin without glare stays bit-for-bit original. No smoothing or tone evening.
- **Hair edge:** segmentation gives the outline. In a band around it, each pixel's opacity comes from its colour between the local backdrop and local hair colour, so the edge follows individual curls. Backdrop colour is re-estimated right next to the head, so wall shading is not keyed in. Edge pixels take the nearby subject colour, which avoids a fringe. Backlit or grey-beige hair, including the outermost tips, is recoloured to the person's own darkest hair colour with curl texture kept. The zone runs above eye level and outside the face outline. Pale pixels qualify only at the head's outline. Any pixel connected to the face's own skin through smooth, skin-hued pixels is never touched; this skin check matches hue and tracks the chroma loss caused by shading, so shaded forehead or temple skin stays protected. On the test portrait the step changes 0 pixels on the face, ears and forehead.
- **Outline wisps:** out-of-focus outer curls key as faint fuzz, but each strand is still a dark line over the wall. A dark-line filter on the source finds them, and their strength relative to the local hair/wall contrast becomes their opacity, capped at 70%. This only runs above the eye line from the face landmarks, so the neck, shoulders and clothing keep the original edge. On a plain wall the filter response stays below a tenth of the threshold. Faint detached fragments are removed so nothing floats beside the hair. The hair-tip and sharpening steps measure their local averages over the subject only, so the backdrop next to the outline no longer darkens edge hair into a rim.
- **Curl definition:** the coil highlights already in the source are measured at source resolution with a line (ridge) filter that keeps thin bright arcs and rejects isolated speckle. The arcs are lifted, the dark gaps between coils are deepened slightly, and pixel speckle under them is smoothed. Strength is relative to local brightness, so it reads the same on dark or light hair. It uses the same hair zone and skin protection as the colour step and leaves a thin band at the outline alone. No strands are painted in; the pattern is the person's own. On the test portrait it changes 0 pixels on the face, ears, forehead or anywhere below eye level.
- **Studio black:** hair that is already black or very dark brown is deepened to a neutral near-black (base brightness 24 of 255), and a small warm or cool lighting cast is removed. The change is a scale factor, so curl highlights keep their relative contrast. It fades out for lighter hair: if the person's darkest hair is brighter than 45 it is reduced, and above 70 it is skipped. A clear hue (brown, auburn) is kept. On the test portrait the hair goes from an average brightness of 38 with a warm cast to 27, untinted, matching the reference.
- **Hairline and skin protection (all hair steps):** shading leaves skin's saturation, (max−min)/max, unchanged or raises it, while thin hair over skin lowers it. So the hairline's hair/skin mix is treated as hair, while shaded skin stays protected. Any small patch enclosed by skin, such as a mole, scar or blemish, counts as skin. The hair steps fade in over a few pixels from skin, so the hairline stays a soft transition.
- **Detail finish:** three-scale luminance sharpening (structure, pores/strands, edges) at the final 600 DPI size, thresholded against noise and halo-limited. Colour ratios are kept and nothing is synthesised.

On the test portrait, landmark shape deviation from the original is 0.61% of eye distance, and face sharpness (Laplacian variance) is 2.2× the source.

## Size standards (R2)

Each preset carries a numeric composition spec used for cropping and checked after cropping (`report['framing']`, warnings `head_size_out_of_range` / `eye_position_out_of_range`):

| Preset | Chin-to-crown | Eye line from bottom |
|---|---|---|
| 35×45 mm (ICAO/Schengen) | 71–80% (32–36 mm), target 34 mm | 47–70% |
| US 2×2 in | 50–69% (25–35 mm), target 60% | 56–69% |
| 1×1 in | 50–69% | 56–69% |
| 40×60 mm | 53–61%, target ≈34 mm | — |

With a replacement background, the crop may extend above a tightly framed source; that area becomes plain background instead of cutting the hair.

Segmentation tries `isnet-general-use`, then `u2net_human_seg`, then `u2netp` (override with `PASSPORT_SEG_MODELS`). The mask is cleaned (stray blobs removed, holes filled), edge-refined with a guided filter, and edge colours are recovered with PyMatting foreground estimation, which removes the coloured halo from the old backdrop.

## Photo review

The API returns a JSON array of `{code, severity, message}` records in `X-Photo-Warnings`. Validation failures return structured warnings in the error body. The frontend displays these records and does not expose a stale result for download after settings change.

Checks cover missing/multiple faces, source and face resolution, head proximity to source edges, inadequate cropping room, uncertain eyes, suspected profile poses, excessive tilt, uneven/unverified shoulders, segmentation uncertainty and nonuniform upper backgrounds. Multiple faces and unusably small sources are rejected. Review warnings are heuristic signals: yaw, ear visibility, lighting, permanent marks, background rules and biometric placement still need human inspection against the relevant authority’s requirements.

## Reuse and privacy

Processing is local-first. There are no image databases, saved source-photo files, cloud image providers, Redis services or background job queues. Original files are never overwritten. Multipart uploads may be temporarily spooled by the web framework; upload handles are closed after every request and the app does not intentionally persist source photographs.

A process-local cache holds up to eight processed PNGs (32 MB total) and two segmentation alpha masks (16 MB total), each for at most three minutes. Expiry timers remove entries even when no new request arrives. Model work is serialized for reuse and dispatched off the async API loop. Export type, copy count and paper spacing are excluded from the processing key; every export uses the same processed pixels. Changing background colour can reuse the same mask. This cache is not shared between server processes. The frontend explains the brief memory retention.

## Print and exports

All output is tagged at 600 DPI (set `PASSPORT_DPI` to change it; the test suite pins 300). Physical sizes never change: 35×45 mm is 827×1063 px, and the landscape 4×6 sheet is 3600×2400 px, six inches wide and four inches tall. Individual photos are never shrunk to fit more copies.

- Exact 2×2-inch photos: two copies side by side.
- Standard 35×45 mm: four, six or eight copies in two rows.
- Other existing presets: 1×1 inch and 40×60 mm, subject to their physical capacity.
- Cutting gaps use up to 4 mm with at least 2 mm outer padding. Thin grey corner marks in the gutters show where to cut, so white-background photos are easy to trim; they never touch a photo.
- Individual PNG/JPG and sheet PNG/JPG, PDF and editable DOCX are supported.
- Word places each photo as a separate page-relative floating picture, so it can be moved, cropped, replaced or deleted independently. Editing the picture size changes its physical passport dimensions.
- PDF and DOCX page dimensions remain exactly 6×4 inches. Print at actual size / 100%.

The print preview uses the same layout calculation as all print exports. The photo preview shows actual photo bounds without an extra white frame.

## Verification

```bash
backend/.venv/bin/python -m unittest discover -s tests -v
npm --prefix frontend run lint
npm --prefix frontend run build
```

Model-dependent tests use mocks for deterministic failure and identity-safety checks. Real authorized portrait checks are local verification only; personal photographs are not committed as test fixtures. Automated geometric/pixel checks do not prove biometric identity or official acceptance.

## Deploying: backend and frontend separately

The two halves are independent and are hosted separately:

| Part | Folder | What it is | Host it on |
|---|---|---|---|
| **API** | `backend/` | FastAPI photo processing, Docker image | Any Docker host with ~2 GB RAM (Cloud Run, Hugging Face Spaces, Render, Fly, a VPS) |
| **Website** | `frontend/` | Next.js app that calls the API | Vercel, Netlify, or any Node host |

### API (backend)

```bash
docker build -t fotolab-api backend
docker run -p 8000:8080 -e PASSPORT_CORS_ORIGINS=https://your-site.example fotolab-api
```

Or `docker compose up --build` from the repository root. The container listens on `$PORT` (default 8080); the background-removal models are baked into the image.

| Variable | Purpose |
|---|---|
| `PORT` | Port to listen on (default 8080; most hosts set it). |
| `PASSPORT_CORS_ORIGINS` | Websites allowed to call the API from a browser, comma-separated, e.g. `https://fotolab.vercel.app`. `*` allows any site. Localhost ports 3000/3001 are always allowed. |

Endpoints (interactive docs at `/docs`):

- `GET /api/health` – `{"status":"ok"}`
- `GET /api/presets` – photo sizes and their rules
- `POST /api/render` – multipart form: `photo` (file) plus options such as `preset`, `background`, `bg_color`, `framing_style`, `export` (`png`, `jpg`, `sheet-png`, `sheet-jpg`, `pdf`, `docx`) and `copies`. Returns the file; review results are in the `X-Photo-Warnings` header (JSON). Photos needing a retake get `422` with the reasons.

```bash
curl -F photo=@me.jpg -F preset=uk -F export=png https://your-api.example/api/render -o photo.png
```

Hugging Face Spaces (free, no card): create a Docker Space, then `./deploy-hf.sh https://huggingface.co/spaces/<you>/<space>` publishes `backend/` to it.

### Website (frontend)

Set `NEXT_PUBLIC_API_URL` to the API's address (e.g. `https://your-api.example`) when building. On Vercel: import the repository, set **Root Directory** to `frontend`, and add `NEXT_PUBLIC_API_URL` under Environment Variables. Then add the website's address to the API's `PASSPORT_CORS_ORIGINS`.

Photos are processed in memory and never written to disk; the API keeps a small in-memory cache of recent renders, cleared on restart.

## Usage insights

The API keeps an anonymous record of each preview, download and thumbs up/down
(`backend/usage_log.py`): the settings chosen, the engine's measurements and
the warnings shown. It never stores photos, faces, IP addresses or file names.
Records live in SQLite under `PASSPORT_DATA_DIR` (on Hetzner, the `usage_data`
volume). Set `PASSPORT_USAGE_LOG=off` to disable.

To see what the data suggests about the defaults:

```bash
ssh root@<server> 'cd /opt/fotolab/deploy/hetzner && docker compose exec api python insights.py'
```

Suggestions appear once a pattern has at least 20 sessions behind it. Nothing
changes automatically: you decide which suggested defaults to ship.
