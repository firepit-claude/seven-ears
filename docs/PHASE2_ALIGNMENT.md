# Word-level lyric alignment (optional phase 2)

Phase 1 of the lyrics layer — line-level timing — needs nothing beyond the core install: a
line's start and end come from an LRC or from hand-entered marks, and the reader delivers each
line inside its passage with a motion card. That is enough to *meet* a sung song.

**Phase 2 — word- and syllable-level timing — is optional, and it uses external tools rather
than anything vendored here.** It earns its weight only for songs where individual word
delivery is the point: a word bent, held, broken, or placed off the beat. This document is the
approach and, more importantly, the **limits we measured**, so an implementer knows the floor
before building on it.

## Approach: assemble, don't reinvent

The timed words come from **forced alignment** — the lyrics are known text, fed in, not
recognized — run on a **separated vocal stem**, then **corrected by a human** where the singer
did something the aligner can't follow.

1. **Separate the vocal** from the mix (e.g. HTDemucs / `demucs`). Alignment on a full-band
   mix is far worse; the band never stops, and onset and pitch cues can't isolate a vocal.
2. **Force-align** the known lyric text to the vocal stem with a CTC aligner. We validated
   **torchaudio's `forced_align` with the bundled MMS_FA model.**
3. **Correct by hand** where it slipped — which is the part that matters and does not automate.

### Pinned versions

Because the forced-aligner is a library function and libraries drift, pin the exact versions
you validate against rather than tracking latest. The set we tested:

- `torch` / `torchaudio` **2.5.1** (provides `forced_align` and the MMS_FA bundle)
- `demucs` with the `htdemucs` model for separation

These are **not vendored into Seven Ears** — they are heavy, and the core stays numpy-only.
Install them separately for a phase-2 pipeline.

## Measured limits (the honest floor)

Tested on real songs across genres, with a hand-aligned gold file as ground truth where one
existed and a no-answer-key verdict method where one didn't:

- **Foreground word *starts* are reliable** on clear, serially-sung passages — on the order of
  a ~0.05–0.08 s median error, most words within 0.3 s.
- **Held-note *ends* clip short.** A CTC aligner does not hold a sustained vowel, so a note's
  *end* (and thus its measured duration) is rough. Trust starts, treat ends as approximate.
- **Densely overlapping simultaneous voices exceed single-stream alignment.** One serial text
  stream cannot place two voices singing different words at once. Aligning the foreground voice
  on its *own* pass recovers it well; a sparse background line under a louder voice in the same
  stem remains an open problem (window it by line-level timing, or separate the voices first).
- **Distorted vocals go unstable.** Clear sung and shouted delivery aligns; barked, growled, or
  screamed delivery loses the phonemic structure the aligner needs, and those passages should be
  reported unresolved rather than given confident-looking times.
- **Non-Latin scripts need a romanization step** (the preprocessing used here is Latin-only).
- **A human correction pass is load-bearing, not optional.** The automatic layer carries the
  starts; a person carries the durations, the bends, and the second voice.

## Grading without an answer key

For material no one can hand-mark (a language the marker doesn't read), a single alignment pass
proves nothing. The honest method is a **verdict** per word from independent instruments —
`resolved`, `unresolved`, `out of range`, `no vote` — never a bare number. The core instrument
is **perturbation stability**: align the same text several times under changes that must *not*
move a word (prepended silence with the shift undone, a gain change, a resample round trip, the
mix instead of the stem); a word whose start wanders beyond a tolerance is `unresolved`. A
word's verdict then drives how it displays (see `LYRICS_FORMAT.md`): an unstable word keeps its
line placement and drops its word-level claim. This lets a partial result ship *honestly*
rather than waiting for a certainty that sung alignment can't always earn.
