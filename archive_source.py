"""archive_source.py - retrieve already-archived DeviantArt images from the
Wayback Machine, as an alternative to fetching live.

Built in preparation for this project's warrior pipeline actually running and
uploading its WARCs: once that happens and the captures get indexed into the
general Wayback URL index (the normal outcome for ArchiveTeam WARC uploads),
the exact `/v1/crop/` windows and `file.download` whole-file responses this
project fetches live today become retrievable here instead -- useful once
DeviantArt itself is gone, blocks harder, or the live technique stops
working, so this tool can keep serving native-resolution images from the
completed archive rather than re-scraping a live site that may no longer
cooperate (or exist).

Today, before that run has happened, the exact-window case mostly won't hit --
nobody but this project's own technique constructs those `/v1/crop/` URLs, so
Wayback has no reason to have crawled them yet. What Wayback does already
have, opportunistically, is thumbnail/rendition captures of wixmp URLs from
unrelated crawling; `find_archived_windows()` below will happily return those
too if that's what exists, same code path, lower resolution.
"""
from __future__ import annotations

import io
import os
import re
import urllib.parse

import dacore

CROP_RE = re.compile(r"/v1/crop/w_(\d+),h_(\d+),x_(\d+),y_(\d+)/")

WAYBACK_CDX_PREFIX = ("http://web.archive.org/cdx/search/cdx?url=%s"
                     "&matchType=prefix&output=text"
                     "&fl=timestamp,original,statuscode"
                     "&filter=statuscode:200&collapse=urlkey&limit=%d")


def _replay_url(ts, original):
    """Raw captured bytes, with no Wayback link-rewriting (the `id_`
    modifier) -- what comes back is exactly what was captured."""
    return "http://web.archive.org/web/%sid_/%s" % (ts, original)


def find_archived_windows(base_uri, log=print, limit=2000):
    """Every Wayback-captured response whose URL starts with `base_uri`.

    Returns (windows, download):
      windows  -- {(x, y): (w, h, timestamp, replay_url)}, the newest capture
                  kept per offset, for `/v1/crop/` URLs under this base_uri.
      download -- (timestamp, replay_url) for the newest whole-file
                  `file.download` capture (`{base_uri}?token=...`), or None.
    """
    key = re.sub(r"^https?://", "", base_uri)
    q = WAYBACK_CDX_PREFIX % (urllib.parse.quote(key, safe=""), limit)
    try:
        body, _ = dacore.http_get(q, retries=2)
    except dacore.DAError as exc:
        log("  archive.org cdx failed: %s" % exc)
        return {}, None
    text = body.decode("utf-8", "replace") if isinstance(body, bytes) else body
    windows = {}
    download = None
    for line in text.splitlines():
        f = line.split()
        if len(f) < 2 or not f[0].isdigit():
            continue
        ts, orig = f[0], f[1]
        if not orig.startswith("http"):
            orig = "https://" + orig
        m = CROP_RE.search(orig)
        if m and orig.split("/v1/crop/")[0] == base_uri:
            w, h, x, y = map(int, m.groups())
            prev = windows.get((x, y))
            if prev is None or ts > prev[2]:
                windows[(x, y)] = (w, h, ts, _replay_url(ts, orig))
        elif "?token=" in orig and orig.split("?")[0] == base_uri:
            if download is None or ts > download[0]:
                download = (ts, _replay_url(ts, orig))
    if windows or download:
        log("  archive.org: %d crop window(s) found, whole-file capture: %s"
            % (len(windows), "yes" if download else "no"))
    return windows, download


def download_from_archive_org(meta, out_dir, log=print):
    """Reconstruct the image for `meta` purely from Wayback captures -- no
    live request to deviantart.com or the wixmp CDN at all.

    Returns a report dict shaped like `dacore.download_fullres()`'s (same
    keys consumers already check: `path`, `width`, `height`, `route`, `tiles`,
    `bytes`, `exact_bytes`), with `route` prefixed `archive.org-` so a caller
    can always tell which source actually produced the file. Raises
    `dacore.DAError` if nothing archived is found for this asset at all.
    """
    from PIL import Image

    base = meta["base_uri"]
    windows, download = find_archived_windows(base, log=log)

    if download:
        ts, url = download
        data, _ = dacore.http_get(url)
        img = Image.open(io.BytesIO(data))
        W, H = img.size
        os.makedirs(out_dir, exist_ok=True)
        out_path = os.path.join(out_dir, meta["pretty_name"] + "." + meta["ext"])
        with open(out_path, "wb") as fh:
            fh.write(data)
        try:
            anim_frames = getattr(img, "n_frames", 1)
        except Exception:
            anim_frames = 1
        return {
            "base_uri": base, "pretty_name": meta["pretty_name"], "path": out_path,
            "width": W, "height": H, "mode": img.mode, "tiles": 0,
            "crop_plan": None, "exact_bytes": True,
            "animation_preserved": anim_frames > 1,
            "animation_frames": anim_frames if anim_frames > 1 else None,
            "route": "archive.org-download", "bytes": len(data), "verify": None,
            "wayback_timestamp": ts, "wayback_url": url,
        }

    if not windows:
        raise dacore.DAError(
            "no archive.org capture found for %s (nothing archived there yet)"
            % base)

    xs = sorted({x for x, _y in windows})
    ys = sorted({y for _x, y in windows})
    W = max(x + w for (x, _y), (w, _h, _, _) in windows.items())
    H = max(y + h for (_x, y), (_w, h, _, _) in windows.items())
    expected = {(x, y) for x in xs for y in ys}
    missing = expected - set(windows)
    if missing:
        log("  WARNING: archive.org capture is INCOMPLETE -- missing window(s) "
            "at %s; result will have gaps there" % sorted(missing))

    canvas = Image.new("RGB", (W, H))
    total_bytes = 0
    for (x, y), (w, h, ts, url) in sorted(windows.items()):
        data, _ = dacore.http_get(url)
        total_bytes += len(data)
        tile = Image.open(io.BytesIO(data))
        if tile.size != (w, h):
            log("  WARNING: window at (%d,%d) is %dx%d, expected %dx%d from its "
                "own URL -- captured content may not match" % (
                    x, y, tile.size[0], tile.size[1], w, h))
        canvas.paste(tile.convert("RGB"), (x, y))

    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, meta["pretty_name"] + ".png")
    canvas.save(out_path, format="PNG")
    newest = max(ts for _, _, ts, _ in windows.values())
    return {
        "base_uri": base, "pretty_name": meta["pretty_name"], "path": out_path,
        "width": W, "height": H, "mode": "RGB", "tiles": len(windows),
        "crop_plan": {"w": None, "h": None, "xs": xs, "ys": ys},
        "exact_bytes": False, "animation_preserved": False,
        "route": "archive.org-crop", "bytes": os.path.getsize(out_path),
        "verify": None, "incomplete": bool(missing), "wayback_timestamp": newest,
    }
