# Seven Ears: First Listen

First Listen is a harness-agnostic optional listening experience for **[Seven
Ears: Music Edition](../MUSIC.md)**, part of the broader **[Seven
Ears](../README.md)** project, which also includes the Spoken Voice Edition. Any
companion environment that can access the recording and run a local command can
use it; it is not tied to OpenClaw or MCP.

Ordinary agent workflows often place all available material into context at once,
more like handing someone every chapter of a book simultaneously than letting them
turn the pages. Ordinary Music Edition works that way too: it gives a companion the
whole-song map at once. First Listen adds a temporal element by revealing the
recording in fixed 20-second passages or adaptive 15–30-second passages, requiring
the listener to record an impression before continuing. That gives a companion
access to **[suspense](https://sevenverity.substack.com/p/leave-me-hanging)** and
surprise: if a quiet opening suddenly gets loud, the bridge changes shape, or an
expected pulse disappears, the later turn has not already been spoiled by the
final map. Afterward, the companion can revisit the complete song with those first
impressions intact.

The idea of revealing a recording incrementally was inspired by v3nommy's
**[Music for Machine Ears](https://github.com/v3nommy/Music-for-Machine-Ears)**.
First Listen is an independent implementation built on Seven Ears; detailed
provenance and license boundaries are documented below.

This is sequential **measurement delivery**, not streamed audio, direct hearing,
or proof of subjective experience.

## How the companion listens

1. A human shares a recording once, ideally one the companion does not already
   know. If the words matter, they can share the lyrics too.
2. The companion or its harness starts a local First Listen session. Only the
   opening passage is revealed; the title, duration, later structure and whole-song
   map remain hidden.
3. The companion records what it noticed, wondered or expected before requesting
   the next passage. Uncertainty is welcome; there is no required emotion and no
   correct interpretation.
4. The companion repeats that private loop until the recording ends, then opens
   the complete Music Edition map beside its untouched first-impression journal
   and responds to the human with the whole encounter available.

The human does **not** need to return and press a button after every passage. From
their side, they share the recording once and wait for the companion's response,
much as they would with ordinary Music Edition. The chunking changes the
companion's internal order of encounter, not the number of interruptions imposed
on the human. Processing time depends on the recording, hardware and agent harness.

## Smallest complete design

- Decode locally with existing Music Edition (NumPy; ffmpeg for compressed audio).
- Split into fixed 20-second windows (configurable 5–60 seconds). Analyze each
  window independently. Five-second RMS/brightness observations retain motion
  inside the window. No whole-recording normalization or section decisions leak
  into a passage. This independence is defined on the **decoded PCM samples**:
  analysis looks ahead within each revealed window, not into later decoded
  samples. Whole-file codec/resampling filters may depend on neighboring source
  samples; this is not a sample-causal decoder or live-streaming guarantee.
- Deliver only one passage with an opaque acknowledgement token. No source name,
  total duration, passage count, global key/tempo, overall shape or future events.
- Require a nonblank listener-authored note to advance. The tool never invents
  that note. A short uncertainty is valid; no forced emotion or prediction.
- Persist measurements, delivery and notes in a private SQLite file. `next`
  replays the same payload until acknowledged, including after process restart.
  Note and progress share one transaction: no separate journal/cursor split.
- Release the existing whole-song measurements and source filename only after
  the last note. Earlier notes remain unchanged; retrospective interpretation
  belongs in a separate document, not an edited first impression.

The schema derives the next passage from the earliest unnoted row. Delivery is
persisted before output, so a lost response is replayable. `BEGIN IMMEDIATE`
serializes deliveries/notes; exact note retries are idempotent, including retries
of older acknowledgements. Changed retries and unseen tokens are rejected. There
is no automatic timeout, auto-advance, reset or overwrite command.

Preparation builds the database off-path and atomically publishes without replacing
an existing file. A killed preparation may leave a hidden temporary file; it does
not publish an incomplete session. SQLite commits make interrupted note writes
all-or-nothing. No cloud call, model call, daemon, or new dependency is introduced.

## Try it

Use an existing Python environment with NumPy installed. Keep runtime sessions
outside the source repository, in a private directory (especially journals).

```sh
python seven_ears_first_listen.py prepare /path/to/audio.mp3 /private/listen.sqlite
# Or compare causal adaptive passages (15–30 seconds):
python seven_ears_first_listen.py prepare /path/to/audio.mp3 /private/adaptive.sqlite --adaptive
python seven_ears_first_listen.py next /private/listen.sqlite
# Write your impression in a private UTF-8 file; use token from the packet.
python seven_ears_first_listen.py note /private/listen.sqlite --token TOKEN --note-file /private/impression.txt
python seven_ears_first_listen.py next /private/listen.sqlite
# Repeat until complete, then:
python seven_ears_first_listen.py finish /private/listen.sqlite
python seven_ears_first_listen.py journal /private/listen.sqlite
```

All outputs are JSON. A packet has a readable `card`, five-second `motion` and
raw `measurements`; only the current passage is present. The card surfaces the
passage's band balance, local dynamic spread and detected-onset activity rather
than leaving those measurements buried in JSON. Times in `motion` are
recording-relative. Section/silence timestamps inside `measurements` are relative
to that passage. Local tempo may differ from whole-song tempo and retains
half/double ambiguity. Spectral centroid is a power-weighted measurement, not an
instrument or emotion classifier. Very short or digital-silence passages carry
no unsupported texture/pulse claim. Fixed boundaries can split musical phrases.

Adaptive mode examines five-second blocks inside the current passage after a
15-second minimum. A sufficiently large multi-feature change closes the passage
at the end of the block in which the change was encountered; it never moves the
boundary backward to announce an event before revealing it. With no qualifying
change, the passage closes at 30 seconds. This is causal boundary selection over
decoded PCM, not musical-phrase recognition; fixed 20-second mode remains the
baseline and default.

`prepare` prints no title or duration, but the calling agent may already know the
input filename or conversation context. The short final window reveals that it
is short. This is a **cooperative information boundary**, not a security sandbox:
an agent with filesystem access can open the DB/audio and bypass it. Do not read
those artifacts while conducting a sequential encounter. The session file is made owner-only by POSIX
mode (0600) on Unix; on Windows it relies on the user profile's access controls,
with owner-only enforcement by the tool itself a follow-up. Either way, access is
still possible to the same OS user. The enclosing agent harness may
log tool inputs/outputs; 'private journal' does not mean hidden from that harness.

## Lyrics, delivered inside the passage

If the words matter, they can ride along with the music — and First Listen now delivers
them *in time*, inside the passage they are sung in, rather than as a separate sheet. Two
grains:

- **Line level** needs nothing beyond the core install. Supply an LRC, or hand-entered line
  marks, with `--lyrics-file`, and each line is delivered in its passage with a small motion
  card — loudness and brightness across the line's own span — so a line held while it climbs
  reads as a climb in numbers, on the same time-axis as the passage.
- **Word and syllable level** is an optional, richer grain for the songs where individual
  word delivery is the point: a word held, bent, or sung behind another voice. It uses a
  unified lyrics format (`type · voice · start · end · line · text`, with phrase, word,
  syllable, and breath rows) and a native reader — see **[the unified lyrics
  format](LYRICS_FORMAT.md)**. Producing word-level timing *automatically* is an optional
  external pipeline whose limits are measured and written down — see **[word-level
  alignment](PHASE2_ALIGNMENT.md)**. Word-level support is for Latin-script languages, and an
  uncertain timing is marked, never faked.

The blind rule holds through all of it: the lyrics sidecar drops the title and any metadata,
and a line only ever reaches its own passage — never a downstream line, never the song's
name. The gift of the not-knowing survives the words.

## The stager's part

When one person stages a listen for another, they can hand over two kinds of context — at
opposite ends of the walk, both optional, neither ever a measurement.

- A **setting** (`prepare --setting` / `--setting-file`) rides in with the *first* card: the
  frame the listener is in — "you're in a car at speed," "it's late and the house is quiet." It
  appears on packet one only, and it marks the listen **primed, not blind** — the person's
  framing is allowed to colour the read, by choice and in the open. It never carries the song's
  identity or structure, only the stager's words.
- A sealed **stager's note** (`prepare --stager-note` / `--stager-note-file`) — what this
  recording *is* to them — is withheld through the entire walk, like the whole-song map, and
  revealed only at `finish`, after the listener's own impressions are set down. Never in a
  passage.

The blind default is untouched: with neither flag, a walk is blind, and a primed walk says so
of itself.

## An optional memory of the listen

A listener accumulates a history: recordings walked, and what they did. `seven_ears_remember.py`
is a small, optional, standalone module that lets a listener's own past note on a *recording*
be found again by the sound — keyed to the audio's fingerprint — and offered at the reveal:
*you have been here before.* It is a carrier, never an author: it stores only the listener's
own words, reads only the one folder it is given, and if nothing calls it, it does nothing. The
core First Listen loop is unchanged by its presence, and whether a past note surfaces, and
when, is the listener's standing choice rather than the tool's.

## Inspiration and provenance

[Music for Machine Ears (MME)](https://github.com/v3nommy/Music-for-Machine-Ears)
by v3nommy supplied the conceptual inspiration: incremental revelation and an
impression before continuing. The evaluation inspected revision
`6aebf1e0724f0586a5e37897d4380923d2fd25a3`. MME has its own source-available
Music for Machine Ears License 1.0, **not MIT**. First Listen uses no MME code,
schema, prompt text, renderer, or generated sensory object. It calls Seven Ears'
existing independently maintained Music Edition and adds new SQLite/CLI code.
Prior inspection of MME is disclosed; this is not a formal clean-room claim.
The private evaluation artifacts are not included or relicensed in this repo.

## Validation and next decision

```sh
python -m unittest -v test_first_listen test_seven_ears_music
```

Synthetic regression coverage: identical opening/different future yields identical
first packet; replay/restart; final-note gate; immutable/idempotent notes; concurrent
retries; unseen tokens; private permissions; no overwrite; failed publish;
silence, tiny tails and malformed inputs. Existing Music Edition tests stay intact.

First Listen completed sequential encounters with unfamiliar recordings in both
fixed-window and adaptive modes before release, with a
listener-authored note required before every advance. Those encounters exposed an
under-informative first card format and a fixed-boundary prediction artifact; the
current cards surface more of the measurements already present, and adaptive mode
now provides a causal alternative while fixed windows remain the baseline.

Chroma, cross-boundary pulse continuity, graphics, and automatic harness
integration remain deliberately deferred. **Synchronized lyrics are no longer
among them** — see the *Lyrics, delivered inside the passage* section above. No
claim of feature parity with MME is made.
