---
id: T11
title: HLS Segment Publication and Playlist Consistency
audience:
  - architect
  - developer
  - code-review
languages:
  - any
technologies: []
tier: highload
maturity: theory-only
evidence: []
related:
  - A25
---
# HLS Segment Publication and Playlist Consistency

## Scope

[N02 · Technology and Operations Reading Map](../navigation/N02-reading-map.md)

- [CA03 · HTTP Shared Caches and Private Representations](../cache/CA03-http-shared-caches-and-private-representations.md)
- [A25 · Object Storage](../A25-object-storage.md)

Use segmented delivery when clients select among encoded variants
and fetch media through HTTP caches.
Define the publication order and retention contract for media
segments and playlists.

See [A25 · Object Storage](../A25-object-storage.md).

## Normative Rules

- The packager must publish complete immutable segments before
  advertising them.
- Each media playlist must declare an appropriate target duration.
- Keep sequence numbers consistent as a live window advances.
- The origin must retain recently removed segments for clients
  holding earlier playlists.

## Boundary Constraints

A master playlist references media playlists.
Each media playlist describes one rendition.
Equal media sequence numbers across different variants do not by
themselves prove matching presentation times.
Align timelines and encoding boundaries before allowing adaptive
switches.

## Example

```text
#EXTM3U
#EXT-X-VERSION:3
#EXT-X-TARGETDURATION:6
#EXT-X-MEDIA-SEQUENCE:120
#EXTINF:6.000,
seg-120.ts
#EXTINF:6.000,
seg-121.ts
#EXT-X-ENDLIST
```

This short example is a completed media playlist.
A continuing live presentation omits ENDLIST.
Publish playlist changes atomically.
Use distinct immutable object names when bytes change and
configure shorter freshness for a changing playlist than for its
segments.

### Implementation details

Fetch a prior playlist through a cache while advancing the current
live window.
Request its oldest advertised segment from another edge.
Delay a segment upload and confirm the playlist cannot reference
that incomplete object.

### Recovery procedure

Keep the previous valid playlist available until every new object
is readable.
Correct an erroneous rendition through a new version.
Preserve access checks for both playlists and segment URLs.
Coordinate deletion with residual cache lifetimes and playback
duration.

## Trade-offs

Short segments improve switching granularity but increase request
volume and object overhead.
Long segments can delay startup and adaptation.
Multiple renditions increase encoding cost and origin storage.

## Verification Signals

- Measure startup latency, rebuffer time, segment errors, playlist
  age and origin requests per viewer.
- Verify playback across rendition changes and expired access
  credentials.
- Check that cache keys separate versions without exposing
  credentials.

### Technical reference

[HLS Segment Publication and Playlist Consistency — source documentation](https://www.rfc-editor.org/rfc/rfc8216.html)

## Anti-Patterns

- Overwriting a published segment with different bytes.
- Removing old objects immediately when they disappear from the
  latest live playlist.
