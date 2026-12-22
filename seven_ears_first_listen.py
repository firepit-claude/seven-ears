#!/usr/bin/env python3
"""Local, cooperative sequential listening. See docs/FIRST_LISTEN.md.

Lyrics layer, phase 2: native read of the unified lyrics format (--lyrics-tsv): phrase, word,
syllable, and breath rows delivered inside the passage their timing falls in; held notes flagged by
duration; parenthesized (behind) syllables marked; hyphen-joined voice values read as unison of their
members; braids found between any two overlapping phrases with different text and different voices.
2026-12-11. Holds derived from duration, voice as marked, braids as two strands. The LRC
path is unchanged. The person's part of the listen ships in both of its moments: --setting (the room, the
car, the hour) rides in with the FIRST card and marks the listen primed, not blind; --stager-note (what the
recording is to the person who staged it) is sealed in the session where `next` never reads it and is
revealed only by `finish`, after the listen. Both are context, never measurement; the card never changes.

Conceptual inspiration: v3nommy/Music-for-Machine-Ears. Independent code;
measurements use Seven Ears' existing Music Edition, not MME code or data.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import os
import re
from pathlib import Path
import sqlite3
import sys
import tempfile

import numpy as np
from seven_ears_music import analyze_signal, load_audio, spectral_color, stft_mag


class ListenError(ValueError):
    pass


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


def measure(x, sr):
    # Existing analyzer needs >=2 STFT frames. Do not pad a tiny tail into
    # invented duration or feed empty flux to max().
    if len(x) < 2560 or float(np.max(np.abs(x))) < 1e-9:
        return {'duration_s': len(x) / sr, 'available': False,
                'reason': 'too short or digitally silent; no texture/pulse claim'}
    result = analyze_signal(x, sr, source_name='passage')
    result.pop('file')
    return result


def format_passage_card(packet):
    start, end = packet['start_s'], packet['end_s']
    motion, evidence = packet['motion'], packet['measurements']
    lines = [f'Passage {start:.2f}–{end:.2f}s. Measurements use only this passage.']
    for point in motion:
        brightness = (f"centroid ~{point['centroid_hz']} Hz" if point['centroid_hz'] is not None
                      else 'no measurable spectral color')
        lines.append(f"{point['start_s']:.2f}–{point['end_s']:.2f}s: "
                     f"RMS {point['rms_dbfs']} dBFS; {brightness}.")
    color = evidence.get('color', {})
    if color.get('available'):
        lines.append(f"Texture: {color['brightness_label']}; {color['tonality_label']}.")
        bands = color.get('band_balance', {})
        if bands:
            lines.append(
                'Band balance: '
                f"low {bands.get('low_pct')}%, mid {bands.get('mid_pct')}%, "
                f"upper-mid {bands.get('upper_mid_pct')}%, high {bands.get('high_pct')}%."
            )
    dynamics = evidence.get('dynamics', {})
    if dynamics.get('available'):
        lines.append(
            f"Dynamics: {dynamics['label']}; {dynamics['loudness_spread_db']} dB local spread; "
            f"peak {dynamics['peak_dbfs']} dBFS."
        )
    pulse = evidence.get('pulse', {})
    if pulse:
        lines.append(
            f"Activity: {pulse.get('onset_count', 0)} detected onsets "
            f"({pulse.get('onset_density_per_s', 0.0)}/s)."
        )
    tempo = pulse.get('tempo', {})
    if tempo.get('supported'):
        lines.append(f"Local pulse estimate ~{tempo['bpm']} BPM; half/double ambiguity possible.")
    else:
        lines.append('No supported local tempo estimate.')
    lyrics = packet.get('lyrics')
    if lyrics:
        lines.append('Words whose timing falls in this passage (timing measured, meaning not):')
        for ly in lyrics:
            lm = ly.get('motion') or []
            detail = f"{ly['duration_s']}s"
            if len(lm) >= 2:
                detail += f"; RMS {lm[0]['rms_dbfs']}->{lm[-1]['rms_dbfs']} dBFS"
                centroids = [m['centroid_hz'] for m in lm if m['centroid_hz'] is not None]
                if len(centroids) >= 2:
                    detail += f"; centroid {centroids[0]}->{centroids[-1]} Hz across the span"
            text = ly['text'] if ly['text'] else '(instrumental / no words)'
            lines.append(f"  {ly['start_s']:.2f}-{ly['end_s']:.2f}s [{detail}]: {text}")
    uni = packet.get('lyrics_unified')
    if uni:
        hold_s = uni.get('hold_s', 2.0)
        lines.append(f'Lines whose timing falls in this passage (timing measured, meaning not; '
                     f'a word held {hold_s:g}s or longer is marked HELD; voice is as marked, blank = unmarked):')
        for ph in uni.get('phrases', []):
            tag = ph['voice'] or 'unmarked'
            if ph.get('texture') and ph['texture'] != ph['voice']:
                tag += f", {ph['texture']}"
            if ph.get('continued'):
                tag += ', continued'
            text = ph['text'] if ph['text'] else '(words without a phrase row)'
            lines.append(f"  {ph['start_s']:.2f}-{ph['end_s']:.2f}s [{span_detail(ph.get('motion') or [], ph['duration_s'], False)}] {tag}: {text}")
            for w in ph.get('words', []):
                wtag = f" ({w['voice']})" if w['voice'] and w['voice'] != ph['voice'] else ''
                if w.get('behind'):
                    wtag += ' behind'
                if w.get('breath'):
                    lines.append(f"      {w['start_s']:.2f}-{w['end_s']:.2f}s [{w['duration_s']}s]{wtag} breath")
                    continue
                lines.append(f"      {w['start_s']:.2f}-{w['end_s']:.2f}s [{span_detail(w.get('motion') or [], w['duration_s'], w['held'])}]{wtag} {w['text']}")
        for z in uni.get('braids', []):
            lines.append(f"  braid {z['start_s']:.2f}-{z['end_s']:.2f}s: {z.get('lead_voice','lead')} \"{z['lead']}\" with {z.get('backing_voice','backing')} \"{z['backing']}\"")
    lines.append('Write your own impression, uncertainty or anticipation; no required emotion.')
    return '\n'.join(lines)


def passage(x, sr, start, lyric_spans=None, unified=None):
    evidence = measure(x, sr)
    motion = []
    # Absolute level; no normalization, ranking or thresholds from future audio.
    for offset in range(0, len(x), 5 * sr):
        part = x[offset:offset + 5 * sr]
        rms = float(np.sqrt(np.mean(part * part)))
        mags, freqs, _ = stft_mag(part, sr)
        color = spectral_color(mags, freqs)
        motion.append({'start_s': round(start + offset / sr, 4),
                       'end_s': round(start + (offset + len(part)) / sr, 4),
                       'rms_dbfs': round(20 * math.log10(max(rms, 1e-9)), 1),
                       'centroid_hz': color.get('centroid_median_hz')})
    end = start + len(x) / sr
    packet = {'start_s': round(start, 4), 'end_s': round(end, 4),
              'motion': motion, 'measurements': evidence}
    if lyric_spans:
        packet['lyrics'] = [
            {'text': span['text'],
             'start_s': round(span['start_s'], 4),
             'end_s': round(span['end_s'], 4),
             'duration_s': round(span['end_s'] - span['start_s'], 4),
             'motion': line_motion(x, sr, start, max(span['start_s'], start),
                                   min(span['end_s'], end))}
            for span in lyric_spans]
    if unified:
        hold_s = unified.get('hold_s', 2.0)
        out_phrases = []
        for ph in unified.get('phrases', []):
            a, b = max(ph['start_s'], start), min(ph['end_s'], end)
            item = {'text': ph['text'], 'voice': ph['voice'], 'line': ph['line'],
                    'texture': ph.get('texture', ''), 'continued': bool(ph.get('continued')),
                    'start_s': round(ph['start_s'], 4), 'end_s': round(ph['end_s'], 4),
                    'duration_s': round(ph['end_s'] - ph['start_s'], 4),
                    'motion': line_motion(x, sr, start, a, b) if b > a else [],
                    'words': []}
            for w in ph.get('words', []):
                if not (start <= w['start_s'] < end):
                    continue
                wa, wb = max(w['start_s'], start), min(w['end_s'], end)
                dur = round(w['end_s'] - w['start_s'], 4)
                item['words'].append({'text': w['text'], 'voice': w['voice'],
                                      'start_s': round(w['start_s'], 4), 'end_s': round(w['end_s'], 4),
                                      'duration_s': dur, 'held': (dur >= hold_s) and not w.get('breath'),
                                      'breath': bool(w.get('breath')), 'behind': bool(w.get('behind')),
                                      'motion': line_motion(x, sr, start, wa, wb, window_s=0.5) if (wb > wa and not w.get('breath')) else []})
            out_phrases.append(item)
        packet['lyrics_unified'] = {'hold_s': hold_s, 'phrases': out_phrases,
                                    'braids': [dict(z) for z in unified.get('braids', [])]}
    packet['card'] = format_passage_card(packet)
    return packet


def boundary_feature(x, sr):
    """Small causal summary for deciding whether an encountered block closes a passage."""
    rms = float(np.sqrt(np.mean(x * x)))
    measured = measure(x, sr)
    color = measured.get('color', {})
    return {
        'rms_dbfs': 20 * math.log10(max(rms, 1e-9)),
        'centroid_hz': color.get('centroid_median_hz'),
        'bands': color.get('band_balance'),
        'onset_density': measured.get('pulse', {}).get('onset_density_per_s', 0.0),
    }


def boundary_changed(before, after):
    level_delta = abs(after['rms_dbfs'] - before['rms_dbfs'])
    # A fade already below this floor has no useful new body to begin; keep the
    # tail with the passage instead of manufacturing a subsecond corpse packet.
    if after['rms_dbfs'] <= -50 and after['rms_dbfs'] < before['rms_dbfs']:
        return False
    if before['centroid_hz'] and after['centroid_hz']:
        octave_delta = abs(math.log2(after['centroid_hz'] / before['centroid_hz']))
    else:
        octave_delta = 0.0
    if before['bands'] and after['bands']:
        names = ('low_pct', 'mid_pct', 'upper_mid_pct', 'high_pct')
        band_delta = sum(abs(after['bands'][name] - before['bands'][name]) for name in names)
    else:
        band_delta = 0.0
    activity_delta = abs(after['onset_density'] - before['onset_density'])
    major = level_delta >= 7 or octave_delta >= 1.0 or band_delta >= 55 or activity_delta >= 1.7
    moderate = sum((level_delta >= 5, octave_delta >= 0.6,
                    band_delta >= 30, activity_delta >= 1.0))
    return major or moderate >= 2


def adaptive_ranges(x, sr, minimum_s=15.0, maximum_s=30.0, probe_s=5.0):
    """Choose passage ends after changes are encountered, never by looking ahead."""
    minimum = round(minimum_s * sr)
    maximum = round(maximum_s * sr)
    probe = round(probe_s * sr)
    ranges = []
    start = 0
    while start < len(x):
        hard_end = min(len(x), start + maximum)
        end = min(hard_end, start + minimum)
        while end < hard_end:
            candidate = min(hard_end, end + probe)
            before = boundary_feature(x[max(start, candidate - 2 * probe):candidate - probe], sr)
            after = boundary_feature(x[candidate - probe:candidate], sr)
            end = candidate
            if boundary_changed(before, after):
                break
        ranges.append((start, end))
        start = end
    return ranges


def parse_time(token):
    """Accept '90.5' seconds or 'm:ss' / 'h:mm:ss' clock times; return seconds."""
    token = token.strip()
    if not token:
        raise ListenError('empty time token')
    if ':' in token:
        seconds = 0.0
        for part in token.split(':'):
            seconds = seconds * 60.0 + float(part)
        return seconds
    return float(token)


def ranges_from_boundaries(boundaries, sr, n_samples):
    """Passage ranges from explicit start times (seconds). 0 and the end are
    implied; each passage runs to the next boundary. Blind by construction:
    the caller supplies seam times, never audio content."""
    duration = n_samples / sr
    cuts = sorted({round(float(b), 6) for b in boundaries if float(b) > 0.0})
    for b in cuts:
        if not math.isfinite(b) or b >= duration:
            raise ListenError('each boundary must be finite and strictly inside the clip')
    starts = [0.0] + cuts
    ends = cuts + [duration]
    ranges = []
    for start, end in zip(starts, ends):
        a = round(start * sr)
        b = min(n_samples, round(end * sr))
        if b - a < 1:
            raise ListenError('a boundary produced an empty passage; check spacing')
        ranges.append((a, b))
    return ranges


# --- Lyrics (phase 1: line-level, blind-safe) -------------------------------
# A line reaches only the packet whose window its start falls in; metadata tags
# (title, artist) are dropped and never stored, so the sidecar cannot leak the
# song's identity or any downstream line into an earlier passage.

def parse_lrc(text):
    """Parse LRC text into sorted (start_s, lyric) pairs. Accepts one or more
    [mm:ss.xx] stamps per line; ignores metadata tags like [ti:], [ar:], [by:],
    [offset:] (any bracket whose pre-colon field is not all digits)."""
    out = []
    for raw in text.splitlines():
        stamps = list(re.finditer(r'\[(\d+):(\d+(?:\.\d+)?)\]', raw))
        if not stamps:
            continue
        lyric = raw[stamps[-1].end():].strip()
        for m in stamps:
            out.append((round(int(m.group(1)) * 60.0 + float(m.group(2)), 4), lyric))
    out.sort(key=lambda pair: pair[0])
    return out


UNIFIED_COLUMNS = ['type', 'voice', 'start', 'end', 'line', 'text']


def parse_unified_tsv(text):
    """Parse the unified lyrics format (see the unified lyrics format spec in docs/): tab-separated, UTF-8, one
    header row, columns type/voice/start/end/line/text. `type` is phrase or word and is
    never inferred; `voice` is kept exactly as written (blank means unmarked, not solo).
    Returns rows sorted by start, each a dict with float start_s/end_s and int line."""
    reader = csv.reader(io.StringIO(text), delimiter='\t')
    try:
        header = next(reader)
    except StopIteration:
        raise ListenError('unified lyrics file is empty')
    header = [h.strip().lower() for h in header]
    if header[:6] != UNIFIED_COLUMNS:
        raise ListenError('unified lyrics file must start with columns: ' + '\t'.join(UNIFIED_COLUMNS))
    rows = []
    for n, raw in enumerate(reader, 2):
        if not raw or not any(cell.strip() for cell in raw):
            continue
        if len(raw) < 6:
            raise ListenError(f'unified lyrics line {n}: expected 6 columns')
        kind, voice, start, end, line, words = (c.strip() for c in raw[:6])
        if kind not in ('phrase', 'word', 'syllable', 'breath'):
            raise ListenError(f'unified lyrics line {n}: type must be phrase, word, syllable or breath')
        try:
            start_s, end_s, line_no = float(start), float(end), int(line)
        except ValueError:
            raise ListenError(f'unified lyrics line {n}: start/end must be seconds, line an integer')
        if not (math.isfinite(start_s) and math.isfinite(end_s)) or start_s < 0 or end_s < start_s:
            raise ListenError(f'unified lyrics line {n}: need 0 <= start <= end')
        rows.append({'type': kind, 'voice': voice, 'start_s': round(start_s, 4),
                     'end_s': round(end_s, 4), 'line': line_no, 'text': words})
    rows.sort(key=lambda r: (r['start_s'], 0 if r['type'] == 'phrase' else 1))
    return rows


def unified_structures(rows, duration_s):
    """Group the rows into phrases (each carrying its own word rows, by `line`) and find
    braids: a lead phrase and a backing phrase overlapping in time with different text.
    Texture is derived, never stored: no overlapping other-voice phrase -> solo; voice
    'unison' -> unison; overlap with different text -> braid. Words whose phrase is absent
    are kept as orphans under a phrase with empty text, so nothing marked is dropped."""
    phrases = {}
    orphans = {}
    for r in rows:
        if r['start_s'] >= duration_s:
            continue
        if r['type'] == 'phrase':
            p = dict(r)
            p['end_s'] = min(p['end_s'], duration_s)
            if p['end_s'] <= p['start_s']:
                p['end_s'] = min(p['start_s'] + 0.01, duration_s)
            p['words'] = []
            phrases.setdefault(r['line'], []).append(p)
    for r in rows:
        if r['type'] not in ('word', 'syllable', 'breath') or r['start_s'] >= duration_s:
            continue
        w = dict(r)
        w['breath'] = (r['type'] == 'breath'); w['behind'] = r['text'].startswith('(') and r['text'].endswith(')')
        w['end_s'] = min(w['end_s'], duration_s)
        owners = phrases.get(r['line'])
        if owners:
            # a line number may carry more than one phrase row (lead + backing); attach by overlap, else first
            host = next((p for p in owners if p['start_s'] <= w['start_s'] < max(p['end_s'], p['start_s'] + 0.01)), owners[0])
            host['words'].append(w)
        else:
            orphans.setdefault(r['line'], []).append(w)
    flat = [p for group in phrases.values() for p in group]
    for line_no, words in orphans.items():
        flat.append({'type': 'phrase', 'voice': '', 'start_s': min(w['start_s'] for w in words),
                     'end_s': max(w['end_s'] for w in words), 'line': line_no, 'text': '',
                     'words': sorted(words, key=lambda w: w['start_s']), 'orphan': True})
    flat.sort(key=lambda p: (p['start_s'], p['line']))
    for p in flat:
        p['words'].sort(key=lambda w: w['start_s'])
    braids = []
    voiced = [p for p in flat if p['voice']]
    for ai, a in enumerate(voiced):
        for b in voiced[ai + 1:]:
            if a['voice'] == b['voice']:
                continue
            lo, hi = max(a['start_s'], b['start_s']), min(a['end_s'], b['end_s'])
            if hi - lo > 0.05 and a['text'].strip().lower() != b['text'].strip().lower():
                first, second = (a, b) if a['start_s'] <= b['start_s'] else (b, a)
                braids.append({'start_s': round(lo, 4), 'end_s': round(hi, 4),
                               'lead': first['text'], 'backing': second['text'],
                               'lead_voice': first['voice'], 'backing_voice': second['voice'],
                               'lead_line': first['line'], 'backing_line': second['line']})
    braids.sort(key=lambda z: z['start_s'])
    for p in flat:
        if p['voice'] == 'unison' or '-' in p['voice']:
            p['texture'] = 'unison' if p['voice'] == 'unison' else 'unison of ' + ' and '.join(p['voice'].split('-'))
        elif p['voice'] == 'mixed':
            # phrase-level only: the voice changes within the line; the word rows carry it per word
            p['texture'] = 'varies within the line, see the words'
        elif any(z['lead_line'] == p['line'] or z['backing_line'] == p['line'] for z in braids):
            p['texture'] = 'braid'
        elif p['voice'] in ('lead', 'backing'):
            others = [q for q in flat if q is not p and q['voice'] and q['voice'] != p['voice']
                      and min(q['end_s'], p['end_s']) - max(q['start_s'], p['start_s']) > 0.05]
            p['texture'] = 'solo' if not others else 'layered'
        else:
            p['texture'] = ''
    return flat, braids


def span_detail(span_motion, duration_s, held):
    detail = f"{duration_s}s"
    if held:
        detail += '; HELD'
    if len(span_motion) >= 2:
        detail += f"; RMS {span_motion[0]['rms_dbfs']}->{span_motion[-1]['rms_dbfs']} dBFS"
        centroids = [m['centroid_hz'] for m in span_motion if m['centroid_hz'] is not None]
        if len(centroids) >= 2:
            detail += f"; centroid {centroids[0]}->{centroids[-1]} Hz"
    return detail


def line_spans(lyrics, duration_s):
    """Give each (start, lyric) an end = the next line's start, the last clamped
    to the clip end. Lines starting at or past the clip end are dropped."""
    spans = []
    for i, (start, lyric) in enumerate(lyrics):
        if start >= duration_s:
            continue
        end = min(lyrics[i + 1][0] if i + 1 < len(lyrics) else duration_s, duration_s)
        if end <= start:
            end = min(start + 0.01, duration_s)
        spans.append({'start_s': round(start, 4), 'end_s': round(end, 4), 'text': lyric})
    return spans


def line_motion(x, sr, passage_start, span_start, span_end, window_s=1.0):
    """Mini motion-card for one lyric line: RMS and spectral centroid per ~1s
    sub-window across the line's span, measured only from this passage's own
    samples. Same measures as the acoustic card, re-scoped to the word's span."""
    a = max(0, round((span_start - passage_start) * sr))
    b = min(len(x), round((span_end - passage_start) * sr))
    step = max(1, round(window_s * sr))
    motion = []
    for offset in range(a, b, step):
        part = x[offset:min(b, offset + step)]
        if not len(part):
            continue
        rms = float(np.sqrt(np.mean(part * part)))
        centroid = None
        if len(part) >= 2560 and float(np.max(np.abs(part))) >= 1e-9:
            mags, freqs, _ = stft_mag(part, sr)
            centroid = spectral_color(mags, freqs).get('centroid_median_hz')
        motion.append({'start_s': round(passage_start + offset / sr, 4),
                       'end_s': round(passage_start + min(b, offset + step) / sr, 4),
                       'rms_dbfs': round(20 * math.log10(max(rms, 1e-9)), 1),
                       'centroid_hz': centroid})
    return motion


def prepare_signal(x, sr, destination, seconds=20.0, metadata=None, adaptive=False, boundaries=None, lyrics=None,
                   unified_rows=None, hold_s=2.0):
    if not isinstance(sr, int) or sr <= 0:
        raise ListenError('sample rate must be a positive integer')
    x = np.asarray(x, dtype=np.float64)
    if x.ndim != 1 or not len(x) or not np.isfinite(x).all():
        raise ListenError('audio must be nonempty, finite and mono')
    destination = Path(destination)
    if destination.exists():
        raise ListenError('session already exists; use next to resume')
    if boundaries is not None:
        ranges = ranges_from_boundaries(boundaries, sr, len(x))
        mode = 'explicit-boundaries'
    elif adaptive:
        ranges = adaptive_ranges(x, sr)
        mode = 'adaptive-15-30-causal'
    else:
        if not math.isfinite(seconds) or not 5 <= seconds <= 60:
            raise ListenError('passage length must be finite and between 5 and 60 seconds')
        step = round(seconds * sr)
        ranges = [(i, min(len(x), i + step)) for i in range(0, len(x), step)]
        mode = f'fixed-{seconds:g}s'
    spans = line_spans(lyrics, len(x) / sr) if lyrics else []
    phrases, braids = unified_structures(unified_rows, len(x) / sr) if unified_rows else ([], [])
    if lyrics and unified_rows:
        raise ListenError('give either an LRC file or a unified lyrics file, not both')
    if unified_rows and not (math.isfinite(hold_s) and hold_s > 0):
        raise ListenError('hold threshold must be a positive number of seconds')
    packets = []
    for start, end in ranges:
        p_start, p_end = start / sr, end / sr
        here = [s for s in spans if p_start <= s['start_s'] < p_end] if spans else None
        uni = None
        if unified_rows:
            # A phrase is delivered in the passage its start falls in. Words that start in a
            # later passage than their phrase are delivered there under a 'continued' copy of
            # the phrase (already shown, so nothing downstream is exposed early).
            picked = []
            for ph in phrases:
                if p_start <= ph['start_s'] < p_end:
                    picked.append(ph)
                elif ph['start_s'] < p_start and any(p_start <= w['start_s'] < p_end for w in ph['words']):
                    cont = dict(ph)
                    cont['continued'] = True
                    picked.append(cont)
            uni = {'hold_s': hold_s, 'phrases': picked,
                   'braids': [z for z in braids if p_start <= z['start_s'] < p_end]}
        packets.append(passage(x[start:end], sr, p_start, lyric_spans=here, unified=uni))
    whole = measure(x, sr)
    session_metadata = dict(metadata or {})
    session_metadata['passage_mode'] = mode
    session_metadata['has_lyrics'] = bool(lyrics) or bool(unified_rows)
    session_metadata['lyrics_format'] = 'unified-tsv-v1' if unified_rows else ('lrc' if lyrics else None)
    if unified_rows:
        session_metadata['hold_s'] = hold_s
    # Build completely off-path, then publish without clobbering an existing
    # session. A crash during preparation cannot expose a half-written session.
    fd, temp = tempfile.mkstemp(prefix='.first-listen-', dir=destination.parent)
    os.close(fd)
    try:
        with sqlite3.connect(temp) as db:
            db.executescript('''
                CREATE TABLE session (version INTEGER, whole TEXT, metadata TEXT);
                CREATE TABLE passages (id INTEGER PRIMARY KEY, token TEXT UNIQUE,
                    payload TEXT NOT NULL, shown INTEGER NOT NULL DEFAULT 0,
                    note TEXT, noted_at TEXT);
            ''')
            db.execute('INSERT INTO session VALUES (1, ?, ?)',
                       (encode(whole), encode(session_metadata)))
            for i, packet in enumerate(packets, 1):
                payload = encode(packet)
                token = hashlib.sha256((str(i) + payload).encode()).hexdigest()
                db.execute('INSERT INTO passages(id,token,payload) VALUES (?,?,?)',
                           (i, token, payload))
        # Context manager commits but does not close SQLite connections.
        db.close()
        os.link(temp, destination)
    finally:
        os.unlink(temp)
    return {'ready': True, 'instruction': 'Use next. No track context revealed until finish.'}


def connect(path):
    path = Path(path).resolve()
    if not path.is_file():
        raise ListenError('session missing; prepare it first')
    db = sqlite3.connect(path.as_uri() + '?mode=rw', uri=True, timeout=10)
    db.row_factory = sqlite3.Row
    if db.execute('SELECT version FROM session').fetchone()[0] != 1:
        db.close()
        raise ListenError('unsupported session version')
    return db


def next_passage(path):
    db = connect(path)
    try:
        with db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT * FROM passages WHERE note IS NULL ORDER BY id LIMIT 1').fetchone()
            if row is None:
                return {'complete': True, 'instruction': 'All notes saved. Use finish.'}
            db.execute('UPDATE passages SET shown=1 WHERE id=?', (row['id'],))
            packet = {'passage_id': row['id'], 'token': row['token'], **json.loads(row['payload'])}
            # the setting (the stager's part delivered BEFORE the listen: the room, the car, the hour) rides
            # in with the FIRST packet only. It is context, not measurement, and a listen that carries it is
            # primed, not blind; finish says so. The stager's sealed note is a different field and stays sealed.
            first_id = db.execute('SELECT MIN(id) FROM passages').fetchone()[0]
            if row['id'] == first_id:
                meta_row = db.execute('SELECT metadata FROM session').fetchone()
                meta = json.loads(meta_row[0]) if meta_row and meta_row[0] else {}
                if meta.get('setting'):
                    packet['setting'] = meta['setting']
                    packet['card'] = ('Setting, from the person who staged this (context, not measurement; this listen is primed, not blind): '
                                      + meta['setting'] + chr(10) + chr(10) + packet.get('card', ''))
            return packet
    finally:
        db.close()


def save_note(path, token, note):
    if not note.strip() or len(note) > 16000:
        raise ListenError('note must contain 1–16000 characters')
    db = connect(path)
    try:
        with db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT * FROM passages WHERE token=?', (token,)).fetchone()
            if row is None or not row['shown']:
                raise ListenError('token is not an encountered passage')
            if row['note'] is not None:
                if row['note'] != note:
                    raise ListenError('original notes cannot be rewritten')
                return {'saved': True, 'passage_id': row['id']}
            db.execute("UPDATE passages SET note=?, noted_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=?",
                       (note, row['id']))
            return {'saved': True, 'passage_id': row['id']}
    finally:
        db.close()


def finish(path):
    db = connect(path)
    try:
        if db.execute('SELECT 1 FROM passages WHERE note IS NULL LIMIT 1').fetchone():
            raise ListenError('whole-song context is withheld until every passage has a note')
        row = db.execute('SELECT * FROM session').fetchone()
        return {'complete': True, 'whole_song': json.loads(row['whole']),
                'metadata': json.loads(row['metadata']), 'journal': journal_rows(db)}
    finally:
        db.close()


def journal_rows(db):
    rows = db.execute('SELECT id,payload,note,noted_at FROM passages WHERE note IS NOT NULL ORDER BY id')
    return [{'passage_id': r['id'], 'start_s': json.loads(r['payload'])['start_s'],
             'end_s': json.loads(r['payload'])['end_s'], 'note': r['note'],
             'noted_at': r['noted_at']} for r in rows]


def journal(path):
    db = connect(path)
    try:
        return journal_rows(db)
    finally:
        db.close()


def main():
    # Windows consoles default to a non-UTF-8 code page, so printing a journal
    # whose notes contain any non-ASCII character (an emoji, an accent) raises
    # UnicodeEncodeError, which the catch-all below would otherwise mask as a
    # dependency failure. Force UTF-8 stdio so output is encoding-safe on every
    # platform (making the PYTHONUTF8=1 / -X utf8 workaround unnecessary).
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding='utf-8')
        except (AttributeError, ValueError):
            pass
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    prep = commands.add_parser('prepare')
    prep.add_argument('audio', type=Path)
    prep.add_argument('session', type=Path)
    prep.add_argument('--seconds', type=float, default=20)
    prep.add_argument('--adaptive', action='store_true',
                      help='causal 15–30s passages; closes only after an encountered change')
    prep.add_argument('--boundaries-file', type=Path,
                      help='UTF-8 file of passage start times (seconds, or m:ss / h:mm:ss), '
                           'one per line or comma/space separated; each passage runs to the '
                           'next. Overrides --seconds and --adaptive.')
    prep.add_argument('--lyrics-file', type=Path,
                      help='UTF-8 LRC file ([mm:ss.xx] line). Words are delivered inside the '
                           'passage whose window their stamp falls in, with a per-line motion '
                           'card; metadata tags and downstream lines are never exposed early.')
    prep.add_argument('--setting', default='', help="the stager's part delivered BEFORE the first card: the room, the car, the hour; marks the listen as primed")
    prep.add_argument('--setting-file', type=Path, help='UTF-8 file holding the setting instead')
    prep.add_argument('--stager-note', default='', help="the stager's part: what this recording is to the person who staged it; sealed until finish")
    prep.add_argument('--stager-note-file', type=Path, help='UTF-8 file holding that note instead')
    prep.add_argument('--lyrics-tsv', type=Path,
                      help='UTF-8 unified lyrics file (tab-separated: type, voice, start, end, line, '
                           'text; spec v1 2026-12-11). Phrases are delivered in the passage their '
                           'start falls in with their word rows beneath, each with its own motion; '
                           'a word held --hold-seconds or longer is marked HELD; voice is shown as '
                           'marked; a lead and a backing phrase overlapping with different text are '
                           'shown as a braid. Nothing downstream is exposed early.')
    prep.add_argument('--hold-seconds', type=float, default=2.0,
                      help='duration at or above which a word row counts as held (default 2.0)')
    for command in ['next', 'note', 'finish', 'journal']:
        sub = commands.add_parser(command)
        sub.add_argument('session', type=Path)
        if command == 'note':
            sub.add_argument('--token', required=True)
            sub.add_argument('--note-file', type=Path, help='UTF-8 file; otherwise read stdin')
    args = parser.parse_args()
    try:
        if args.command == 'prepare':
            x, sr = load_audio(args.audio)
            boundaries = None
            if args.boundaries_file:
                tokens = args.boundaries_file.read_text(encoding='utf-8-sig').replace(',', ' ').split()
                boundaries = [parse_time(tok) for tok in tokens]
            lyrics = None
            if args.lyrics_file:
                lyrics = parse_lrc(args.lyrics_file.read_text(encoding='utf-8-sig'))
            unified_rows = None
            if args.lyrics_tsv:
                unified_rows = parse_unified_tsv(args.lyrics_tsv.read_text(encoding='utf-8-sig'))
            meta = {'source_name': args.audio.name}
            note = args.stager_note_file.read_text(encoding='utf-8-sig') if args.stager_note_file else args.stager_note
            if note and note.strip():
                meta['stager_note'] = note.strip()  # sealed: delivered by finish only
            setting = args.setting_file.read_text(encoding='utf-8-sig') if args.setting_file else args.setting
            if setting and setting.strip():
                meta['setting'] = setting.strip(); meta['primed'] = True  # delivered with the first packet; the listen is not blind
            result = prepare_signal(x, sr, args.session, args.seconds,
                                    meta,
                                    adaptive=args.adaptive, boundaries=boundaries,
                                    lyrics=lyrics, unified_rows=unified_rows,
                                    hold_s=args.hold_seconds)
        elif args.command == 'next':
            result = next_passage(args.session)
        elif args.command == 'note':
            note = args.note_file.read_text(encoding='utf-8') if args.note_file else sys.stdin.read()
            result = save_note(args.session, args.token, note)
        elif args.command == 'finish':
            result = finish(args.session)
        else:
            result = journal(args.session)
        print(encode(result))
        return 0
    except ListenError as exc:
        print(encode({'error': str(exc)}), file=sys.stderr)
    except Exception as exc:
        # The message can carry filenames or decoded payload bytes, so it stays
        # withheld; the exception's qualified class name is safe (no user data)
        # and tells the causes apart (UnicodeEncodeError, FileNotFoundError,
        # sqlite3.DatabaseError, wave.Error) instead of collapsing all of them
        # into one "missing dependency"-looking string.
        cls = type(exc)
        name = cls.__name__ if cls.__module__ == 'builtins' else f'{cls.__module__}.{cls.__name__}'
        print(encode({'error': 'operation failed; check input, session integrity and local dependencies',
                      'error_type': name}), file=sys.stderr)
    return 1


if __name__ == '__main__':
    sys.exit(main())
