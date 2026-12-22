# Unified Lyrics Format

A single file carrying a song's lyrics at every granularity — phrase, word, syllable,
emphasis, voice and texture — for Seven Ears' lyrics mode. The guiding idea: **the card finds
the event, the word says what it's for.** The same shape serves a hand-marked gold file and an
automatic aligner's output, so the ground truth and the goal wear one format.

Measurement-not-interpretation holds here as everywhere in Seven Ears: the file records what
was sung and when, never what it meant.

## The file

Tab-separated, UTF-8, one header row. Six columns:

```
type    voice   start   end     line    text
```

- **`start`, `end`** — seconds (float). `end - start` is the duration — the load-bearing
  pair. (A start-only format such as plain LRC cannot carry a held note's length.)
- **`line`** — integer; which phrase a row belongs to (the grouping key).
- **`text`** — the phrase line, or the single word/syllable, or a breath token.

## `type` — phrase | word | syllable | breath

- **phrase** — the full line, *what is said*, in proper spelling. `start` is the line onset,
  `end` the next line's onset (its time footprint).
- **word** — one timed word, *how it is sung*, in phonetic-as-performed spelling when that
  differs. A deliberate *subset*: quick connectives may be skipped on purpose.
- **syllable** — the finest sung grain: one timed syllable, text exactly as marked. A trailing
  hyphen joins it to the next syllable of the same word; a syllable with no trailing hyphen
  ends the word. Words are *derived* from syllables by this single join, never stored twice.
- **breath** — a timed row with no lexical content; `text` is the single token `*inhale*`. The
  measurement is its duration.

Keep `type` **explicit, never inferred.** A single-word *line* ("Ooo", "Yeah") is
indistinguishable from a word row without it. A format must be dumb-parseable by plain code,
not reconstructable only by a reasoner.

## `voice` — lead | backing | unison | (blank)

- **lead** — the lead voice (solo when no other voice overlaps it).
- **backing** — a backing voice alone.
- **unison** — two or more voices, *same words*, together.
- **blank** — voice not marked. Blank means *unmarked*, never "solo".

A **hyphen-joined value** (e.g. `lead-backing`) means those named voices singing the same
words together — unison, with the members named; a reader treats it as unison.

**Braid is not a value, it is a structure:** two phrase rows that **overlap in time with
different text** are two voices at once. A native reader renders them as two strands rather
than serializing them into one stream.

**Parentheses** around text mark the stretch sung **behind** — the quieter voice under the
louder one, whichever voice that is. Parentheses encode *position* (behind); the `voice`
column encodes *who*. They are independent, and both are written down rather than left to
reading habit (the "never inferred" rule covers notation).

`voice` is **optional.** Full voice marking is intricate and rare; most files leave it blank
and carry it only when a song earns the detail.

## Derived, never stored

- **Words** — the hyphen-join of consecutive syllables (above).
- **Emphasis** — threshold the duration: a note held past a chosen number of seconds is
  weight-bearing. No separate field; the held-ness is already written as a long duration.
- **Texture** — from voice + overlap + text: no overlap is solo; overlapping same text is
  unison; overlapping different text is a braid.

## Uncertain timing — the verdict

When timing comes from an automatic aligner rather than a marked file, a row may carry a
**verdict**: `resolved`, `unresolved`, `out of range`, or `no vote` — never a bare number
pretending to certainty. The display rule is that **the card never shows a word-onset it
cannot stand behind**:

- **resolved** — word-level highlight at normal grain.
- **unresolved** / **no vote** — the word keeps its line-level placement and drops the
  word-level highlight; it degrades to the coarser grain the tool *can* stand behind.
- **out of range** — printed as a sustained/held span with no onset claim (e.g. a register
  where there are no formants to place). This means "doesn't apply here", not "failed".

The verdict travels with the row, so a downstream reader or agent always sees it.

## Design principles

1. **Phrase text is stored, not derived.** The word/syllable layer is a subset, so unmarked
   connectives can't be reconstructed by grouping. The full line is its own layer.
2. **Keep both spellings.** `phrase` is what is said (proper); `word`/`syllable` is how it is
   sung (phonetic where that differs). The gap between them is the style; flattening them
   deletes the singer.
3. **Preserve hedges.** A marker's uncertainty — a confidence note, a below-audible mark — is
   a measurement, not noise.

## Blind-safe

The lyrics layer never leaks a song's identity or a later line into an earlier passage:
metadata tags (title, artist) are dropped on read, and a line reaches only the passage whose
window its timing falls in.

## Example (illustrative, synthetic)

```
type      voice   start   end     line    text
phrase    lead    0.00    3.20    1       The light goes down
syllable  lead    0.00    0.40    1       The
syllable  lead    0.40    0.80    1       light
syllable  lead    0.80    1.10    1       goes
syllable  lead    1.10    3.20    1       down
breath            3.20    3.55    1       *inhale*
phrase    lead    3.55    7.00    2       and we stay
syllable  lead    3.55    3.90    2       and
syllable  lead    3.90    4.20    2       we
syllable  lead    4.20    7.00    2       stay
```

Here "down" and "stay" are each held (long durations), so a reader surfaces them as the
weight-bearing words of their lines without any separate emphasis field. The words "down" and
"stay" are derived from their single syllables; a multi-syllable word would be written as
`snow-` then `flake` and joined on read.
