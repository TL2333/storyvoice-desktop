# StoryVoice offline package protocol 1.0

`book.aibook` and its nested `book.nvaudio` are ZIP containers. All JSON is UTF-8 and all
time values are integer milliseconds. Producers write version `1.0`; consumers must reject an
unknown major version and a minor version newer than they implement. Unknown JSON fields must be
ignored so that compatible extensions remain readable.

Archive paths use `/` exclusively. Absolute paths, drive-letter paths, backslashes, empty paths,
`.`/`..` traversal, duplicate normalized paths, and symbolic links are invalid. Readers must also
enforce entry-count, expanded-size, per-entry-size, and compression-ratio limits before extracting.

## Hashes and text fingerprint

`source_epub_sha256` is lowercase hexadecimal SHA-256 over the exact bytes stored as `book.epub`.

`content_fingerprint_algorithm` is `storyvoice-spine-segments-sha256-v1`. Implementations reproduce
it as follows:

1. Read `META-INF/container.xml`, then the OPF. Visit HTML/XHTML manifest items in OPF spine order.
2. Remove `script`, `style`, `svg`, `form`, and `nav` subtrees. Visit top-level `p`, `li`,
   `blockquote`, `h1`, `h2`, and `h3` blocks in document order; ignore a block nested inside
   `p`, `li`, or `blockquote`.
3. Join descendant text nodes with U+0020. Treat U+0009–U+000D, U+001C–U+001F, U+0020, U+0085,
   U+00A0, U+1680, U+2000–U+200A, U+2028, U+2029, U+202F, U+205F, and U+3000 as whitespace.
   Collapse each run to one U+0020 and trim both ends. Do not apply Unicode normalization,
   case-folding, or punctuation conversion.
4. Split Chinese sentences after `。！？!?；;…` when another non-closing character follows.
   The closing characters that suppress that boundary are `”’》」』】）)]`. If a block has no
   such boundary, split after `.`, `!`, or `?` followed by whitespace. Trim and discard empties.
5. For each non-empty chapter, use the 1-based OPF spine position as `chNNN`; within the chapter,
   number retained blocks and sentences from 1. A segment ID is
   `chNNN-pNNNN-sNNNN`. Spine order plus these indices defines global segment order.
6. Join normalized segment text in that order with exactly one LF (`U+000A`), with no final LF.
   Hash its UTF-8 bytes without BOM using SHA-256 and encode as lowercase hexadecimal.

This algorithm intentionally describes protocol 1.0 rather than relying on a platform parser's
default `text()` behavior. Any incompatible segmentation change requires a new algorithm identifier
and protocol-major decision. Fixed Android-reproducible inputs, canonical text, UTF-8 bytes, IDs,
and expected hashes live in `test-vectors/content-fingerprint.json`.

Every `chapter_id` is unique. Every `segment_id` is unique across the whole book. A segment must have
`start_ms < end_ms`; ordered segments may have gaps but cannot overlap. A segment end cannot exceed
the declared chapter duration. The chapter duration and probed audio duration may differ by at most
1,000 ms to account for container rounding.

The outer package always has this shape:

```text
book.aibook
├── manifest.json
├── book.epub
└── book.nvaudio
```

The nested package always has this shape:

```text
book.nvaudio
├── manifest.json
├── characters.json
├── audio/
└── sync/
```
