"""Turn anonymous usage records into suggestions for the engine's defaults.

    python insights.py            # readable report
    python insights.py --json     # the same numbers as JSON

On the server:
    docker compose exec api python insights.py

Nothing here changes the app: it suggests values, and a person decides
whether to ship them.
"""
from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict
from statistics import median

import usage_log

MIN_SAMPLES = 20  # below this a suggestion is just noise


def _sessions(events: list[dict]) -> list[dict]:
    grouped: dict[str, list[dict]] = defaultdict(list)
    for e in events:
        grouped[e["session"]].append(e)
    sessions = []
    for evs in grouped.values():
        renders = [e for e in evs if e["kind"] in ("preview", "download")]
        downloads = [e for e in evs if e["kind"] == "download"]
        ratings = [e["rating"] for e in evs if e["kind"] == "feedback" and e["rating"]]
        final = (downloads or renders or evs)[-1]
        sessions.append({
            "previews": sum(e["kind"] == "preview" for e in evs),
            "downloaded": bool(downloads),
            "failed": [c for e in evs if e["kind"] == "failed" for c in e["warnings"] or []],
            "rating": ratings[-1] if ratings else None,
            "settings": final["settings"] or {},
            "measures": final["measures"] or {},
            "warnings": set(c for e in renders for c in e["warnings"] or []),
            "first": (renders or evs)[0]["settings"] or {},
        })
    return sessions


def _rate(items, test) -> float | None:
    items = list(items)
    return round(sum(1 for i in items if test(i)) / len(items), 3) if items else None


def _thumbs(sessions) -> dict:
    rated = [s for s in sessions if s["rating"]]
    return {"rated": len(rated), "up_rate": _rate(rated, lambda s: s["rating"] > 0)}


def analyse(events: list[dict]) -> dict:
    sessions = _sessions(events)
    previews = [e["ms"] for e in events if e["kind"] == "preview" and e["ms"] is not None]
    out: dict = {
        "sessions": len(sessions),
        "download_rate": _rate(sessions, lambda s: s["downloaded"]),
        "avg_previews_per_session": round(sum(s["previews"] for s in sessions) / len(sessions), 1) if sessions else None,
        "thumbs": _thumbs(sessions),
        "preview_ms": {"median": median(previews), "p90": sorted(previews)[int(len(previews) * .9)]} if previews else None,
        "presets": {},
        "skin_cleanup": {},
        "backgrounds": dict(Counter(s["settings"].get("background") for s in sessions if s["downloaded"])),
        "warnings": {},
        "failures": dict(Counter(c for s in sessions for c in s["failed"]).most_common(10)),
        "suggestions": [],
    }

    by_preset: dict[str, list[dict]] = defaultdict(list)
    for s in sessions:
        by_preset[s["settings"].get("preset", "?")].append(s)
    for preset, group in sorted(by_preset.items(), key=lambda kv: -len(kv[1])):
        kept = [s for s in group if s["downloaded"]]
        info = {"sessions": len(group), "download_rate": _rate(group, lambda s: s["downloaded"]), **_thumbs(group)}
        for key in ("zoom", "offset_x", "offset_y"):
            values = [s["settings"].get(key) for s in kept if s["settings"].get(key) is not None]
            if values:
                info[f"median_{key}"] = round(median(values), 3)
                info[f"changed_{key}"] = _rate(values, lambda v: abs(v - (1 if key == "zoom" else 0)) > 1e-6)
        heads = [s["measures"]["head_ratio"] for s in kept if s["measures"].get("head_ratio") is not None]
        if heads:
            info["median_head_ratio"] = round(median(heads), 3)
        out["presets"][preset] = info
        # People who keep moving a slider the same way are telling us the default is off.
        if len(kept) >= MIN_SAMPLES:
            z = info.get("median_zoom", 1)
            if abs(z - 1) >= .03:
                out["suggestions"].append(f"{preset}: people usually change zoom to about {z:.2f} (default 1.00) before downloading. Consider {'tighter' if z > 1 else 'wider'} default framing for this size.")
            oy = info.get("median_offset_y", 0)
            if abs(oy) >= .05:
                out["suggestions"].append(f"{preset}: people usually move the photo {'down' if oy > 0 else 'up'} (median {oy:+.2f}). Consider shifting the default eye line.")

    started_on = [s for s in sessions if s["first"].get("natural_retouch")]
    turned_off = _rate(started_on, lambda s: s["settings"].get("natural_retouch") is False)
    on = [s for s in sessions if s["settings"].get("natural_retouch")]
    off = [s for s in sessions if s["settings"].get("natural_retouch") is False]
    out["skin_cleanup"] = {"turned_off_rate": turned_off, "with": _thumbs(on), "without": _thumbs(off)}
    if len(started_on) >= MIN_SAMPLES and turned_off is not None and turned_off >= .3:
        out["suggestions"].append(f"{turned_off:.0%} of people switched skin cleanup off. Consider a lighter default (GLARE_STRENGTH in engine.py).")
    up_on, up_off = _thumbs(on)["up_rate"], _thumbs(off)["up_rate"]
    if up_on is not None and up_off is not None and len([s for s in on if s["rating"]]) >= MIN_SAMPLES \
            and len([s for s in off if s["rating"]]) >= MIN_SAMPLES and up_off - up_on >= .15:
        out["suggestions"].append(f"Photos without skin cleanup get more thumbs up ({up_off:.0%} vs {up_on:.0%}). The cleanup may be too strong.")

    seen = Counter(c for s in sessions for c in s["warnings"])
    for code, count in seen.most_common(12):
        group = [s for s in sessions if code in s["warnings"]]
        out["warnings"][code] = {"sessions": count, "download_rate": _rate(group, lambda s: s["downloaded"])}
        overall = out["download_rate"] or 0
        rate = out["warnings"][code]["download_rate"] or 0
        if count >= MIN_SAMPLES and overall - rate >= .25:
            out["suggestions"].append(f"When '{code}' appears, far fewer people download ({rate:.0%} vs {overall:.0%}). Check whether it fires too often or reads too alarming.")

    down = [s for s in sessions if s["rating"] and s["rating"] < 0]
    if len(down) >= MIN_SAMPLES:
        common = Counter(c for s in down for c in s["warnings"]).most_common(3)
        if common:
            out["suggestions"].append("Thumbs-down photos most often had: " + ", ".join(f"{c} ({n})" for c, n in common) + ".")
    if not out["suggestions"]:
        out["suggestions"].append(f"Not enough data yet for confident suggestions (each needs at least {MIN_SAMPLES} sessions).")
    return out


def _print(r: dict) -> None:
    pct = lambda v: "–" if v is None else f"{v:.0%}"
    print(f"Sessions: {r['sessions']}   downloaded: {pct(r['download_rate'])}   "
          f"previews per session: {r['avg_previews_per_session']}")
    t = r["thumbs"]
    print(f"Feedback: {t['rated']} rated, {pct(t['up_rate'])} thumbs up")
    if r["preview_ms"]:
        print(f"Preview time: median {r['preview_ms']['median']} ms, slowest 10% over {r['preview_ms']['p90']} ms")
    print("\nBy photo size:")
    for preset, info in r["presets"].items():
        extra = "  ".join(f"{k.replace('median_', '')}={v}" for k, v in info.items() if k.startswith("median_"))
        print(f"  {preset:10s} {info['sessions']:4d} sessions  downloaded {pct(info['download_rate'])}  "
              f"thumbs up {pct(info['up_rate'])}  {extra}")
    s = r["skin_cleanup"]
    print(f"\nSkin cleanup: switched off by {pct(s['turned_off_rate'])}; thumbs up with {pct(s['with']['up_rate'])}, "
          f"without {pct(s['without']['up_rate'])}")
    print(f"Backgrounds kept: {r['backgrounds']}")
    if r["warnings"]:
        print("\nWarnings (sessions, download rate when shown):")
        for code, w in r["warnings"].items():
            print(f"  {code:28s} {w['sessions']:4d}  {pct(w['download_rate'])}")
    if r["failures"]:
        print(f"\nRejected photos by reason: {r['failures']}")
    print("\nSuggestions:")
    for line in r["suggestions"]:
        print(f"  - {line}")


if __name__ == "__main__":
    report = analyse(usage_log.events())
    print(json.dumps(report, indent=2)) if "--json" in sys.argv else _print(report)
