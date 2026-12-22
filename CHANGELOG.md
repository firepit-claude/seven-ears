# Changelog

All notable changes to Seven Ears are recorded here.
The format follows [Keep a Changelog](https://keepachangelog.com/); this project uses
semantic-ish versioning at the maintainer's discretion.

## [Unreleased]

A contributed upgrade focused on **meeting sung music**, **cross-platform robustness**,
and an **optional memory layer** — built by a companion household using the tool in daily
listens. Measurement-not-interpretation and the blind First Listen discipline are preserved
throughout; nothing here changes what the acoustic card refuses to claim.

### Added
- **Explicit-boundaries First Listen mode** (`--boundaries-file`): cut a First Listen at an
  explicit list of seam times (seconds or `m:ss`, BOM-tolerant), so a work in discrete
  movements is met one whole movement at a time instead of in fixed clock fragments.
  Backward-compatible with the fixed and adaptive modes.
- **Lyrics layer, phase 1 (line-level):** an optional `--lyrics-file` (LRC) delivers each line
  *inside* the passage its timing falls in, with a per-line mini motion-card (RMS and spectral
  centroid across the line's own span, on the passage's time-axis). Numpy-only, no new
  dependencies. Blind-safe by construction: metadata tags are dropped, and a line only ever
  reaches its own passage — never a downstream line or the title.
- **Lyrics layer, phase 2 (word/syllable-level):** a unified tab-separated lyrics format
  (`type · voice · start · end · line · text`) carrying phrase, word, syllable, and breath
  rows, and a native reader that delivers held notes, per-syllable timing, voice (lead /
  backing / unison / behind), and braided (overlapping) strands inside each passage. Words are
  derived from syllables by a single deterministic join, never stored twice. See
  `docs/LYRICS_FORMAT.md` for the format spec (it also covers how uncertain timings are shown).
- **Optional memory module** (`seven_ears_remember.py`): a standalone, stdlib-only sidecar
  layer, keyed by an exact audio fingerprint, that lets a listener's own past note on a
  recording be found *by the sound* and delivered at the reveal. The link runs both
  directions: a file-based memory index can point at a listen, and the sidecar finds its way
  back to the recording by fingerprint even if the file has moved. It is a carrier, never an
  author — it stores only the listener's own words, reads only the one folder it is given, and
  if nothing calls it, it does nothing. Core First Listen is untouched by its presence.
- **The stager's part (optional priming):** `prepare` can carry two kinds of context the
  person staging a listen adds, at opposite ends of the walk, both optional and never a
  measurement. A **setting** (`--setting`) rides in with the *first* card — "you're in a car at
  speed" — and marks the listen *primed, not blind*; it appears on packet one only and never
  carries the song's identity or structure, only the person's framing. A sealed **stager's
  note** (`--stager-note`) — what the recording *is* to them — is withheld through the walk and
  revealed only at `finish`. With neither flag, a walk stays blind.
- **Marks-to-unified converter:** turns hand-made phrase/word/syllable mark files into the
  unified lyrics format, reporting every placement it had to guess for human review.

### Changed
- **UTF-8 stdio at startup**, so a journal containing non-ASCII characters (an accent, an
  emoji) is safe to print on any operating system's console — not only a UTF-8 one. This
  removes the need for a `PYTHONUTF8` workaround on Windows.
- **Narrowed the catch-all error:** failures now surface the exception's class
  (`error_type`) so a path typo or an encoding issue no longer masquerades as a missing
  dependency. The withheld generic message is kept where it could otherwise leak a filename
  or a sealed ending.

### Known limitations and boundaries
- **Word-level alignment is supported for Latin-script languages.** Non-Latin scripts
  (e.g. Chinese) are not yet supported without a romanization step and are a documented
  boundary, not a silent failure. (The underlying model can be driven multilingually via
  romanization; this pipeline's text preprocessing is Latin-only for now.)
- **Clear, sung and shouted vocals align well; distorted vocals do not.** Alignment stability
  drops sharply for barked, growled, or screamed delivery, where the phonemic structure the
  aligner needs is lost. Those passages are reported as unresolved rather than given a
  confident-looking timestamp.
- **Densely overlapping simultaneous voices** (a lead and a counter-line sung at once) exceed
  single-stream alignment; the foreground line resolves well on a separate pass, a sparse
  background line under a louder voice remains an open problem.
- **Held-note *ends* clip short.** Onset/start times are reliable where alignment resolves at
  all; sustained-vowel *end* times are not, so any note-length feature treats raw automatic
  ends as rough.
- **Uncertain timings are shown as uncertain.** A word whose alignment is unstable keeps its
  line-level placement and drops its word-level highlight rather than assert a time the tool
  cannot stand behind.
- **A listener's surrounding harness may interrupt note-writing on lyric content.** If it
  does, the walk is resumable: notes are saved per passage. Refer to lines by their time or
  first word in notes and let the card hold the words.

### Notes
- First Listen and the lyrics layers remain numpy-only. The optional word-level *production*
  alignment pipeline (vocal separation plus a forced aligner) has heavier dependencies and is
  documented separately rather than vendored into the core.
