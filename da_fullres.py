#!/usr/bin/env python3
"""da_fullres.py - download DeviantArt deviations at native resolution.

Two routes, auto-selected per asset (``--method auto``, the default): when the
page carries a ``file.download`` token (the uploader enabled downloading),
one request returns the exact original bytes -- this is also the only route
that preserves animation. Otherwise, the WixMP ``/v1/crop/`` window technique
(gallery-dl#9217, comment 6396571273) is used: the ``image.operations`` JWT
embedded in every page authorizes crop windows up to the native size, so
requesting window(s) that tile the whole canvas returns an image at the same
resolution as the original -- reconstructed, not necessarily byte-identical --
without touching the quota-gated ``file.download`` service, which that token
doesn't authorize anyway.

Targets may be:
  * artwork urls        https://www.deviantart.com/<user>/art/<slug>-<id>
  * short urls          https://www.deviantart.com/d/<base36id>
  * WixMP preview urls  https://images-wixmp-.../v1/fill/...?token=...
  * local files         saved page HTML, or a metadata JSON list

Also supports pulling an already-archived image from the Wayback Machine
instead of (or as a fallback from) fetching live -- see ``--source``. Built in
preparation for ArchiveTeam's own warrior pipeline for this project actually
running and getting its captures indexed into Wayback; also works today for
anything some unrelated crawl already captured.

Examples:
  python3 da_fullres.py "https://www.deviantart.com/ariasushiro/art/||Rinny||-586766169"
  python3 da_fullres.py page.html --out-dir dl --tile-w 1280 --tile-h 681
  python3 da_fullres.py meta.json --method download --no-verify
  python3 da_fullres.py "<url>" --source archive.org   # archived copy only
  python3 da_fullres.py "<url>" --warc out.warc.gz      # keep the raw HTTP too
"""
from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import archive_source
import dacore
from warcutil import WarcWriter


def resolve_targets(targets, cookies=None, source="auto"):
    """`source`: "live" fetches the page from deviantart.com only (fails if
    it can't); "archive.org" recovers metadata from a Wayback capture of the
    page instead (works even if the live page is gone or DA's WAF blocks this
    network); "auto" (default) tries live first and falls back to Wayback on
    any failure.
    """
    metas = []
    for target in targets:
        if target.startswith("http"):
            if "wixmp.com" in target:
                metas.extend(dacore.meta_from_preview_url(target))
                continue
            if source == "archive.org":
                found, _ts, _snap = dacore.meta_from_wayback(target)
            elif source == "live":
                html = dacore.fetch_page_html(target, cookies=cookies)
                found = dacore.extract_metadata(html)
            else:
                try:
                    html = dacore.fetch_page_html(target, cookies=cookies)
                    found = dacore.extract_metadata(html)
                    if not found:
                        raise dacore.DAError("no image metadata found in page")
                except dacore.DAError as exc:
                    print("  live page fetch failed (%s); trying archive.org"
                         % exc, file=sys.stderr)
                    found, _ts, _snap = dacore.meta_from_wayback(target)
            if not found:
                raise dacore.DAError("no image metadata found in page: %s" % target)
            metas.extend(found)
        else:
            with open(target, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
            if target.endswith(".json"):
                loaded = json.loads(text)
                metas.extend(loaded if isinstance(loaded, list) else [loaded])
            else:
                metas.extend(dacore.extract_metadata(text))
    return metas


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("targets", nargs="+",
                    help="artwork url(s), preview url(s), saved HTML or meta JSON")
    ap.add_argument("--out-dir", default="downloads")
    ap.add_argument("--tile-w", type=int, default=None,
                    help="force crop window width (default: largest allowed)")
    ap.add_argument("--tile-h", type=int, default=None,
                    help="force crop window height (default: largest allowed)")
    ap.add_argument("--method", choices=["crop", "download", "auto"], default="auto",
                    help="auto (default) = file.download when the asset has that "
                         "token, else /v1/crop/ windows; download = always "
                         "file.download (fails if absent); crop = always "
                         "/v1/crop/ windows, even when download would work")
    ap.add_argument("--no-verify", action="store_true",
                    help="skip pixel comparison against the file.download original")
    ap.add_argument("--cookies", default=None,
                    help="Cookie header for deviantart.com (needed on WAF-blocked nets)")
    ap.add_argument("--source", choices=["live", "archive.org", "auto"], default="auto",
                    help="auto (default) = fetch live, fall back to a Wayback "
                         "capture (of the page, and of the image itself) if "
                         "that fails; live = only ever fetch live; "
                         "archive.org = only ever use Wayback captures, even "
                         "if the live site would work -- for pulling an "
                         "already-archived image once this project's warrior "
                         "pipeline has actually run and DA page/CDN captures "
                         "are indexed, or for anything DA no longer serves")
    ap.add_argument("--json", action="store_true", help="emit reports as JSON")
    ap.add_argument("--warc", default=None,
                    help="also write every raw HTTP response to this .warc.gz "
                         "(live routes only -- not written for --source "
                         "archive.org, which has nothing of its own to "
                         "capture, only Wayback's existing records)")
    args = ap.parse_args(argv)

    warc = WarcWriter(args.warc, extra_fields={
                      "http-header-user-agent": dacore.UA}) if args.warc else None
    metas = resolve_targets(args.targets, cookies=args.cookies, source=args.source)
    reports, failures = [], []
    for meta in metas:
        if args.method == "crop" and not meta.get("ops_token"):
            failures.append({"base_uri": meta["base_uri"], "error": "no ops token"})
            continue
        try:
            if args.source == "archive.org":
                rep = archive_source.download_from_archive_org(
                    meta, args.out_dir, log=print)
            elif args.source == "live":
                rep = dacore.download_fullres(
                    meta, args.out_dir, tile_w=args.tile_w, tile_h=args.tile_h,
                    verify=not args.no_verify, method=args.method, warc=warc)
            else:
                try:
                    rep = dacore.download_fullres(
                        meta, args.out_dir, tile_w=args.tile_w, tile_h=args.tile_h,
                        verify=not args.no_verify, method=args.method, warc=warc)
                except dacore.DAError as live_exc:
                    print("  live fetch failed (%s); trying archive.org"
                         % live_exc, file=sys.stderr)
                    rep = archive_source.download_from_archive_org(
                        meta, args.out_dir, log=print)
            reports.append(rep)
            print("saved %(path)s  %(width)sx%(height)s %(mode)s  tiles=%(tiles)d"
                  "  bytes=%(bytes)d  verify=%(verify)s  route=%(route)s" % rep)
        except dacore.DAError as exc:
            failures.append({"base_uri": meta["base_uri"], "error": str(exc)})
            print("FAILED %s: %s" % (meta["base_uri"], exc), file=sys.stderr)

    if warc:
        warc.close()
    if args.json:
        print(json.dumps({"reports": reports, "failures": failures}, indent=2))
    return 1 if failures and not reports else 0


if __name__ == "__main__":
    sys.exit(main())
