#!/usr/bin/env python3
"""Offline tests for archive_source.py: recovering an already-archived image
from Wayback captures instead of fetching live.

fetch_crop/http_get are never called against the real network here -- CDX
text and the "captured" image bytes are both synthetic, so this runs fast and
deterministic (a real CDX round-trip measured ~18s during development).
"""
import io
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, os.pardir))
sys.path.insert(0, HERE)

import archive_source                               # noqa: E402
import dacore                                        # noqa: E402
from PIL import Image                                # noqa: E402
import numpy as np                                   # noqa: E402

BASE = ("https://images-wixmp-ed30a86b8c4ca887773594c2.wixmp.com"
        "/f/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
        "/dtest01-11111111-2222-3333-4444-555555555555.jpg")
OTHER_BASE = BASE.replace("dtest01", "dtest99")


def _tile_bytes(seed, w=50, h=40):
    arr = np.zeros((h, w, 3), np.uint8)
    arr[:, :, 0] = seed
    buf = io.BytesIO()
    Image.fromarray(arr, "RGB").save(buf, format="PNG")
    return buf.getvalue()


TILES = {
    (0, 0): _tile_bytes(10),
    (50, 0): _tile_bytes(20),
    (0, 40): _tile_bytes(30),
    (50, 40): _tile_bytes(40),
}
DOWNLOAD_BYTES = _tile_bytes(99, w=200, h=160)

CDX_TEXT = "\n".join([
    # the four crop windows of OUR base_uri, tiling a 100x80 canvas
    "20250101000001 %s/v1/crop/w_50,h_40,x_0,y_0/n.png?token=t" % BASE,
    "20250101000002 %s/v1/crop/w_50,h_40,x_50,y_0/n.png?token=t" % BASE,
    "20250101000003 %s/v1/crop/w_50,h_40,x_0,y_40/n.png?token=t" % BASE,
    "20250101000004 %s/v1/crop/w_50,h_40,x_50,y_40/n.png?token=t" % BASE,
    # noise: a DIFFERENT base_uri's crop window -- must not be picked up
    "20250101000005 %s/v1/crop/w_50,h_40,x_0,y_0/n.png?token=t" % OTHER_BASE,
    # noise: DA's own thumbnail-rendition "crop" (extra scl_/q_/strp
    # modifiers after y_, no trailing "/" right after y_N) -- not our format
    "20250101000006 %s/v1/crop/w_150,h_250,x_0,y_0,scl_0.08,q_70,strp/t.jpg?token=t" % BASE,
])

CDX_TEXT_WITH_DOWNLOAD = CDX_TEXT + "\n" + (
    "20250101000007 %s?token=dl" % BASE)


def _fake_http_get_factory(cdx_text):
    def fake(url, headers=None, retries=4, timeout=90, backoff=3.0):
        if "cdx/search" in url:
            return cdx_text.encode(), {}
        for (x, y), data in TILES.items():
            if "x_%d,y_%d" % (x, y) in url:
                return data, {}
        if url.endswith("?token=dl") or "id_/" + BASE + "?token=dl" in url:
            return DOWNLOAD_BYTES, {}
        raise dacore.DAError("unexpected archive.org url in test: %s" % url)
    return fake


def test_find_archived_windows():
    real = dacore.http_get
    dacore.http_get = _fake_http_get_factory(CDX_TEXT)
    try:
        windows, download = archive_source.find_archived_windows(
            BASE, log=lambda *_: None)
    finally:
        dacore.http_get = real
    assert download is None
    assert set(windows) == {(0, 0), (50, 0), (0, 40), (50, 40)}, windows
    for (x, y), (w, h, ts, url) in windows.items():
        assert (w, h) == (50, 40), windows
        assert BASE + "/v1/crop/" in url and "x_%d,y_%d" % (x, y) in url
    print("test_find_archived_windows: 4 crop windows parsed, noise "
          "(other base_uri, DA's own rendition-crop format) excluded")


def test_download_from_archive_org_crop():
    real = dacore.http_get
    dacore.http_get = _fake_http_get_factory(CDX_TEXT)
    meta = {"base_uri": BASE, "pretty_name": "test_item", "ext": "jpg"}
    try:
        tmp = tempfile.mkdtemp()
        rep = archive_source.download_from_archive_org(meta, tmp, log=print)
    finally:
        dacore.http_get = real
    assert rep["route"] == "archive.org-crop"
    assert rep["width"] == 100 and rep["height"] == 80, rep
    assert rep["tiles"] == 4 and not rep["incomplete"]
    assert rep["exact_bytes"] is False
    got = np.asarray(Image.open(rep["path"]).convert("RGB"), dtype=np.int16)
    want = np.zeros((80, 100, 3), np.int16)
    for (x, y), data in TILES.items():
        tile = np.asarray(Image.open(io.BytesIO(data)).convert("RGB"), dtype=np.int16)
        want[y:y + 40, x:x + 50] = tile
    assert np.abs(got - want).max() == 0, "stitched archive.org image mismatch"
    print("test_download_from_archive_org_crop: 4 archived windows stitched "
          "correctly from Wayback captures alone, no live CDN request")


def test_download_from_archive_org_prefers_whole_file():
    real = dacore.http_get
    dacore.http_get = _fake_http_get_factory(CDX_TEXT_WITH_DOWNLOAD)
    meta = {"base_uri": BASE, "pretty_name": "test_item", "ext": "jpg"}
    try:
        tmp = tempfile.mkdtemp()
        rep = archive_source.download_from_archive_org(meta, tmp, log=print)
    finally:
        dacore.http_get = real
    assert rep["route"] == "archive.org-download"
    assert rep["exact_bytes"] is True
    assert open(rep["path"], "rb").read() == DOWNLOAD_BYTES
    print("test_download_from_archive_org_prefers_whole_file: an archived "
          "whole-file (file.download) capture is used in preference to "
          "stitching crop windows, same priority as the live routes")


def test_incomplete_capture_is_flagged():
    cdx = "\n".join(l for l in CDX_TEXT.splitlines() if "x_50,y_40" not in l)
    real = dacore.http_get
    dacore.http_get = _fake_http_get_factory(cdx)
    meta = {"base_uri": BASE, "pretty_name": "test_item", "ext": "jpg"}
    try:
        tmp = tempfile.mkdtemp()
        rep = archive_source.download_from_archive_org(meta, tmp, log=print)
    finally:
        dacore.http_get = real
    assert rep["incomplete"] is True, rep
    print("test_incomplete_capture_is_flagged: a gap in the archived windows "
          "is reported, not silently filled with black")


def test_nothing_archived_raises():
    real = dacore.http_get
    dacore.http_get = _fake_http_get_factory("")
    meta = {"base_uri": BASE, "pretty_name": "test_item", "ext": "jpg"}
    try:
        try:
            archive_source.download_from_archive_org(meta, tempfile.mkdtemp())
            raised = False
        except dacore.DAError:
            raised = True
    finally:
        dacore.http_get = real
    assert raised, "should refuse rather than fabricate an empty image"
    print("test_nothing_archived_raises: no capture at all -> DAError, not "
          "a fabricated empty result")


def main():
    test_find_archived_windows()
    test_download_from_archive_org_crop()
    test_download_from_archive_org_prefers_whole_file()
    test_incomplete_capture_is_flagged()
    test_nothing_archived_raises()
    print("test_archive_source: all passed")


if __name__ == "__main__":
    main()
