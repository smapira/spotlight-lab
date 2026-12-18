# T1-02 attribute follow-up (2026-12-19)

## Outcome

This result set contains two distinct trials. Trial 1, under the dedicated
fixture root, did **not** determine searchability: its RTF/PDF `mdls` values
were `(null)`, and the filename poll never found any of its three fixtures
during the 180-second timeout. Its attribute, filename, and body misses remain
invalid as evidence of attribute searchability.

Trial 2 is a direct positive observation from the parent worktree environment:
an RTF fixture had Title and Keywords values in `mdls`, and `mdfind -onlyin`
queries for both attributes returned the fixture. After the initial report, the
fixture was recreated and the queries were run again; the file was removed after
capturing the results. This supports the bounded statement that Title and
Keywords were searchable for this RTF fixture on the recorded machine. It does
not establish behavior for other formats or metadata paths.

The pre-existing corpus was not modified. A scoped filename query and a
scoped text query against that existing corpus returned their known positive
fixtures, confirming that the CLI adapter was operational while the new
fixture root remained unobservable.

## Environment and protocol

| Item | Observation |
|---|---|
| Run date | 2026-12-19 |
| OS | macOS 26.4.1, build 25E253, arm64 |
| Volume/filesystem | `SpotlightLab`, HFS+; `mdutil -s` reported indexing enabled |
| Fixture root | Dedicated root `attribute-reprobe-2026-12-16` (basename only) |
| Query adapter | `mdfind -onlyin` CLI; `mdls` for attribute inspection |
| Poll | `kMDItemFSName` queries, 5-second interval, 180-second timeout; 35 attempts, 180.01 seconds; 0/3 visible |
| Query timeout | 30 seconds |
| Existing corpus / benchmark / sealed | Not modified; sealed data not accessed |
| Reindexing/importer commands | None (`mdutil -E`, `mdimport` and other reindex operations not used) |

Trial 1 used only the dedicated root. Trial 2 used the volume root
(`/Volumes/SpotlightLab`), a broader query scope; its tokens were unique. The
status query `mdutil -s <research-volume>` was read-only. No indexing settings
were changed.

## Fixtures and metadata creation methods

Fixture file contents are not reproduced here; relative names and test tokens
are sufficient to identify the test.

| Fixture | Format / generation route | Metadata values written by the generator |
|---|---|---|
| `rtf-metadata-positive.rtf` | RTF info group, generated with Python standard library | Title `T1ReprobeRtfTitleK9Q4`; keywords `T1ReprobeRtfKeywordM7P2` |
| `pdf-metadata-positive.pdf` | PDF 1.4-style document Info dictionary, generated with Python standard library | `/Title` `T1ReprobePdfTitleC5V2`; `/Keywords` `T1ReprobePdfKeywordH8W3` |
| `plain-text-control.txt` | Ordinary UTF-8 body-only text | No title/keywords metadata; body token `T1ReprobeBodyTxtR2D6` |

The metadata values above describe what the fixture generators wrote into the
container structures. They are **not** reported as Spotlight-extracted values.
This run did not invoke `mdimport` or any other importer, nor independently
parse the generated files after creation; in particular, the generated PDF
structure/stream validity was not independently checked.

## Observations, separated by question

### (a) Did `mdls` return the attributes?

For each of the three fixtures, the observed `mdls` values were:

| Attribute | Result |
|---|---|
| `kMDItemFSName` | The respective fixture filename was returned |
| `kMDItemContentType` | `(null)` |
| `kMDItemTextContent` | `(null)` |
| `kMDItemTitle` | `(null)` |
| `kMDItemKeywords` | `(null)` |

The PDF and RTF generators wrote metadata values, but Spotlight did not expose
them through `mdls` in this run. The `.txt` control was expected to have no
title or keywords value. Thus there is no fixture for which the
`mdls`-confirmed-value precondition was met.

Per-fixture query observations (return code 0 and no matches in each row):

| Fixture | Title value / attribute query | Keywords value / attribute query | Full-text control | Filename control |
|---|---|---|---|---|
| `rtf-metadata-positive.rtf` | `(null)` / `kMDItemTitle == "*T1ReprobeRtfTitleK9Q4*"` → 0 | `(null)` / `kMDItemKeywords == "*T1ReprobeRtfKeywordM7P2*"` → 0 | `T1ReprobeBodyRtfZ3X8` → 0 | `rtf-metadata-positive` → 0 |
| `pdf-metadata-positive.pdf` | `(null)` / `kMDItemTitle == "*T1ReprobePdfTitleC5V2*"` → 0 | `(null)` / `kMDItemKeywords == "*T1ReprobePdfKeywordH8W3*"` → 0 | `T1ReprobeBodyPdfB6N1` → 0 | `pdf-metadata-positive` → 0 |
| `plain-text-control.txt` | `(null)` / unused token `T1ReprobePlainTitleN4S7` → 0 | `(null)` / unused token `T1ReprobePlainKeywordJ2L5` → 0 | `T1ReprobeBodyTxtR2D6` → 0 | `plain-text-control` → 0 |

For each fixture, `mdls` returned `(null)` for `kMDItemContentType` and
`kMDItemTextContent`, while `kMDItemFSName` returned the fixture name. The
manifest JSON contains every complete query expression.

### (b) Did an attribute-specific `mdfind` query return the fixture?

No fixture was returned by the title or keyword queries. For example, the
RTF queries were:

```text
kMDItemTitle == "*T1ReprobeRtfTitleK9Q4*"cd
kMDItemKeywords == "*T1ReprobeRtfKeywordM7P2*"cd
```

Equivalent queries were run for the PDF values and the unused title/keyword
control tokens on the plain-text fixture. All returned zero results with
return code 0. Because no attribute value was confirmed by `mdls`, and the
fixtures also failed their filename poll, these zero-result queries do not
show that the attributes are unsearchable.

### (c) Full-text and filename controls

For each fixture, a `kMDItemTextContent` query using its body token and a
`kMDItemFSName` query using its basename token both returned zero results.
This confirms that the failure was not isolated to title/keywords. The
pre-existing corpus adapter controls returned:

- `kMDItemFSName` token `labinvoice-042` → `attrfn-labinvoice-042.txt`
- `kMDItemTextContent` token `SpotlightLabProbe` → `generic-body-01.txt`

The existing corpus was queried only as an adapter control and was not
modified. The new-root outcomes remain uninformative about metadata
searchability.

## Commands run

The executed command forms were:

```bash
mdutil -s <research-volume>
mdfind -onlyin <dedicated-fixture-root> \
  'kMDItemFSName == "*<fixture-basename-token>*"cd'  # poll, every 5s
mdls -name kMDItemFSName -name kMDItemContentType \
  -name kMDItemTextContent -name kMDItemTitle -name kMDItemKeywords <fixture>
mdfind -onlyin <dedicated-fixture-root> \
  '<attribute> == "*<known-token>*"cd'
```

The poll timed out at 180 seconds with 0/3 fixture filenames found. No
`mdutil -E`, `mdimport`, or other reindexing command was run.

## Trial 2: experimenter-reported RTF positive

This is a separate trial from the failed dedicated-root attempt above. The
reported generator used Python standard library and wrote the following
tokens into an RTF info group:

| Attribute / control | Token | Reported `mdls` observation | Reported `mdfind` observation |
|---|---|---|---|
| Title | `T1RootRtfTitleK9Q4` | `kMDItemTitle` returned this value | `kMDItemTitle == "*T1RootRtfTitleK9Q4*"cd` returned the fixture |
| Keywords | `T1RootRtfKeywordM7P2` | `kMDItemKeywords` returned this array value | `kMDItemKeywords == "*T1RootRtfKeywordM7P2*"cd` returned the fixture |
| Body control | `T1RootRtfBodyZ3X8` | `kMDItemTextContent` was `(null)` | `kMDItemTextContent == "*T1RootRtfBodyZ3X8*"cd` returned the fixture |
| Filename control | `sl-t1-title-keyword-reprobe-20261219` | `kMDItemFSName` returned the fixture name | The corresponding `kMDItemFSName` query returned the fixture |

The experimenter reported `kMDItemContentType = public.rtf`, indexing enabled,
and a filename poll hit on the second 5-second poll (about 10 seconds). No
`mdimport`, `mdutil -E`, or reindexing operation was used. The query scope was
the `SpotlightLab` volume root, which is broader than Trial 1's dedicated
fixture root; the report states the test tokens were unique and that
`corpus`, `benchmark`, and sealed data were not modified. The successful
trial's OS build and filesystem details were not supplied.

The fixture file was not present when this attached environment checked for
it, so these details are recorded as supplied experiment evidence, not as a
replay performed in this turn. The JSON manifest keeps the reported trial
separate from Trial 1 and records this provenance and scope caveat.

### Bounded inference and allow-list

The reported positive establishes an observed match for `kMDItemTitle` and
`kMDItemKeywords` on **one RTF metadata route**. It does not establish
searchability for `.txt`, PDF, other importers, all indexed files, or other OS
builds. Keep both keys in the already-frozen v1 allow-list; no schema,
compiler, campaign, hash, or golden change is justified or proposed.

## Apple public documentation (accessed 2026-12-19)

- [`kMDItemTitle`](https://developer.apple.com/documentation/coreservices/kmditemtitle) — standard title metadata key.
- [`kMDItemKeywords`](https://developer.apple.com/documentation/coreservices/kmditemkeywords) — standard keywords metadata key.
- [Common Metadata Attribute Keys](https://developer.apple.com/documentation/coreservices/file_metadata/mditem/common_metadata_attribute_keys) — current common-attribute reference.
- [Spotlight Metadata Attributes (archive)](https://developer.apple.com/library/archive/documentation/CoreServices/Reference/MetadataAttributesRef/Reference/CommonAttrs.html) — attribute descriptions and value types.
- [File Metadata Query Expression Syntax (archive)](https://developer.apple.com/library/archive/documentation/Carbon/Conceptual/SpotlightQuery/Concepts/QueryFormat.html) — general attribute-expression, comparison, modifier, and wildcard syntax.
- [Searching File Metadata with `NSMetadataQuery` (archive)](https://developer.apple.com/library/archive/documentation/Carbon/Conceptual/SpotlightQuery/Concepts/QueryingMetadata.html) — searchable fields refer to the metadata attribute reference and depend on metadata being available.

These documents define the standard keys and the general query syntax. They do
not substitute for a current-OS observation that a value is present and
searchable on a particular fixture. In particular, they do not establish that
every file has title or keywords values.

## Allow-list decision

T1's `.txt`-only zero-result capture cannot justify excluding either field.
Trial 1 also remains uninformative because its dedicated root did not index
the fixtures. Trial 2 reports a valid positive observation for both fields
on one RTF route. The frozen v1 schema and `compiler.ALLOWED_ATTRIBUTES`
already contain both attributes; retain them without changing the frozen
schema. Keep applicability beyond the reported RTF route open for further
controlled probes.
