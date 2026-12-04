# da-fullres: download DeviantArt deviations at native resolution

Not affiliated with DeviantArt or Wix. A standalone, user-facing counterpart
to the [deviantart-grab](https://github.com/snavorious/deviantart-grab) /
[deviantart-items](https://github.com/snavorious/deviantart-items) proposed
ArchiveTeam project — same underlying technique, packaged as a command-line
tool for downloading specific deviations yourself, rather than running a
warrior to archive the whole site.

**Why this exists:** DeviantArt limited accounts to 10 downloads **per week**
earlier this year, effectively ending full-resolution downloading even for
backing up your own private favourites. The only known workaround for assets
without a download token —
recovering native resolution via the WixMP `/v1/crop/` window technique — was
proposed as a *theoretical* comment on a GitHub issue, seen by almost no one,
and never implemented by any actual tool before this project (see the
companion repos' READMEs for the full context). This tool:

* Gets the **true original file**, byte for byte, whenever the uploader
  allowed downloading — with **no DeviantArt account at all**. Even before
  the quota existed, downloading required being logged in; this doesn't.
* For everything else, reconstructs an image at the **same resolution** as
  the original. Even a logged-in account only gets a *thumbnail* for content
  not explicitly marked downloadable — a reconstructed full-resolution image
  is leagues ahead of that.

This depends on specific CDN behavior that is not documented or guaranteed
and could be patched at any time — treat it as a narrow, possibly closing
window, not a permanent capability.

Like gallery-dl and similar tools, but gets the **actual native-resolution
file**, not a downscaled rendition — see "How it works" below.

## Install

```
pip install -r requirements.txt
python3 da_fullres.py "https://www.deviantart.com/<user>/art/<slug>-<id>"
```

## Usage

```
python3 da_fullres.py <url-or-file> [<url-or-file> ...] [options]
```

Targets can be an artwork URL, a short URL (`deviantart.com/d/<id>`), a
WixMP preview URL copied straight from a page, a saved page HTML file, or a
JSON file holding a list of metadata dicts (as printed by `--json`).

Useful options:

| Flag | What |
|---|---|
| `--out-dir DIR` | where to save (default `downloads`) |
| `--method {auto,download,crop}` | which route to use (see "How it works") |
| `--source {auto,live,archive.org}` | where to get it from (see below) |
| `--warc FILE.warc.gz` | also save every raw HTTP response, for provenance |
| `--cookies "..."` | needed for mature/gated content, or if DeviantArt's WAF blocks your network |
| `--no-verify` | skip the pixel cross-check against the original (faster) |
| `--json` | print a machine-readable report instead of/alongside the log |

## How it works

Two routes, tried in this order (`--method auto`, the default):

1. **`file.download`** — if the uploader enabled downloading, one request
   returns the *exact original bytes*. The only route that preserves
   animation.
2. **WixMP `/v1/crop/` windows** — otherwise, the page's `image.operations`
   token authorizes crop windows up to the native size
   ([gallery-dl#9217, comment 6396571273](https://github.com/mikf/gallery-dl/issues/9217#issuecomment-6396571273)).
   Requesting window(s) that tile the whole canvas reconstructs an image at
   the **same resolution** as the original — measured pixel-exact for
   truecolor PNG sources, visually/numerically close for palette PNG and
   JPEG (see `dacore.py`'s `download_fullres()` docstring for the fidelity
   table) — without the quota limits the `file.download` endpoint has.

**Mature/gated content** needs `--cookies` from a logged-in, mature-enabled
session. Even when a token for gated content IS found anonymously (e.g. via
an old Wayback capture), it can carry a cryptographic `blur` constraint that
no client-side trick removes — see `dacore.py`'s `meta_from_wayback()`.

## Pulling from the Wayback Machine (`--source`)

```
python3 da_fullres.py "<url>" --source archive.org
```

Built in preparation for ArchiveTeam's own warrior pipeline for this project
(see the companion repos) actually running: once that happens and its
captures are indexed into the general Wayback URL index — the normal outcome
for ArchiveTeam WARC uploads — the exact images this tool fetches live today
become retrievable from the completed archive instead. That's useful once
DeviantArt itself is gone, blocks harder, or the live technique stops
working, and lets this tool keep serving native-resolution images without
re-scraping a live site that may no longer cooperate.

`--source auto` (default) fetches live and falls back to a Wayback capture
only if that fails. `--source live` never falls back. `--source archive.org`
only ever uses Wayback, even if the live site would still work — useful for
verifying what's actually archived, or once the live route no longer applies.

Today, before that warrior run has happened, the `/v1/crop/` case mostly
won't find anything — nobody but this technique constructs those URLs, so
Wayback has no reason to have crawled them yet. What *is* there already,
opportunistically, is the occasional thumbnail/rendition capture from
unrelated crawling, which this also picks up (at lower resolution).

## Tests

```
pip install pillow numpy zstandard warcio
python3 tests/test_core.py tests/test_extract.py tests/test_archive_source.py
python3 tests/test_tiling.py   # hits the live WixMP CDN, read-only
```

The first three are fully offline. `test_archive_source.py` uses synthetic
Wayback CDX data (a real CDX round-trip is slow, ~15-20s) and checks the
stitching, the whole-file-preferred-over-crop-windows priority, incomplete-
capture detection, and the "nothing archived" failure case.

## WARC output (`--warc`)

Records are written with [`warcio`](https://github.com/webrecorder/warcio) —
the library ArchiveTeam's own Python-based warrior pipelines import, not a
hand-rolled serializer — so digests are `sha1:<base32>` (matching the IIPC
spec's own examples, Common Crawl and Heritrix), every HTTP fetch gets a
paired `request` record via `WARC-Concurrent-To` plus `WARC-IP-Address`, and
`Content-Type` follows the spec (`application/http; msgtype=...` for
request/response, the real media type only for sidecar `resource` records).
Cross-checked with `warcio`'s own `check`/`index` CLI, not just this
project's own reader.

## Other problems

This is an independent tool, not affiliated with ArchiveTeam, DeviantArt, or
the Internet Archive. Open an issue here.
