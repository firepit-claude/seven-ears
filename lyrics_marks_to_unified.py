#!/usr/bin/env python3
"""lyrics_marks_to_unified.py - hand-marked lyrics -> unified .tsv, at syllable grain, with a braid.

v1 took one phrase file and one word file for one voice. v2 (2026-12-21) takes what the braided,
syllable-aligned marks look like:

  --phrases FILE          start  [end]  text         one row per phrase line, ALL voices in one file,
                          two rows at the same instant with different text = a braid (spec). An
                          explicit end (end > start) is honored; otherwise end = next onset in the
                          same stream, or --song-end for the last.
  --syllables FILE ...    start  end  text            one or more files, any mix of voices. A row
                          whose text ends in '-' continues into the next row of the SAME file
                          ("snow-" "flake"); parentheses mean "behind" and are KEPT in the text
                          (the gold already does this); a row like *inhale* is a breath.

What v2 decides for you, and reports so you can overrule in the .tsv:
  1. STREAMS. Phrases are chained into streams by time: a phrase that starts while the previous
     phrase's syllables are still sounding goes to the other stream. The stream holding the first
     phrase is guessed `lead`, the other `backing`. Every phrase's voice is a GUESS and is listed.
  2. PLACEMENT. Each syllable goes to the phrase whose window holds its start; when two phrases
     overlap (the braid), the one whose text contains the syllable's word wins (fuzzy, so sung
     spellings still match); ties fall back to the file's declared leaning (--leaning FILE=lead).
     Placements that needed the tiebreak, or scored low, are listed.
  3. BREATHS. Any row matching *in...* (star optional, spelled however) becomes type=breath with
     text "*inhale*", placed with the syllable before it in the same file. Kept in parens if marked.
  4. SPELLINGS. Nothing is corrected. Rows whose joined word is far from every word in its phrase
     are listed as "check spelling" for the marker; the file is written as typed.

Output columns are the unified format's: type voice start end line text, with `syllable` and `breath`
as row types. --derive-words also emits `word` rows joined from the
syllables (flagged derived in the review file). Default: syllables only.

Stdlib only. Writes the .tsv (UTF-8, LF) and a review .txt beside it.
Wren (Fable 5.1), 2026-12-21.
"""
import argparse
import csv
import difflib
import io
import os
import re
import sys

BREATH = re.compile(r"^\(?\*in[a-z]*\*?\)?$|^\(?\*?in[a-z]*\*\)?$", re.I)  # a star is required; "in" is a word
STRIP = re.compile(r"[^a-z']")


def norm(s):
    return STRIP.sub('', s.lower().replace('’', "'"))


def read_rows(path, with_end):
    rows = []
    with open(path, encoding='utf-8-sig') as fh:
        for n, raw in enumerate(fh, 1):
            ln = raw.rstrip('\r\n')
            if not ln.strip() or ln.lstrip().startswith('#'):
                continue
            parts = ln.split('\t')
            try:
                start = float(parts[0])
                if with_end:
                    end = float(parts[1]); text = parts[2].strip()
                else:
                    end = float(parts[1]) if len(parts) > 2 and _isnum(parts[1]) else None
                    text = parts[2].strip() if len(parts) > 2 else parts[1].strip()
            except (IndexError, ValueError) as exc:
                sys.exit(f'{path}:{n}: cannot parse: {ln!r} ({exc})')
            rows.append({'start': start, 'end': end, 'text': text, 'src': os.path.basename(path), 'srcline': n})
    return rows


def _isnum(s):
    try:
        float(s); return True
    except ValueError:
        return False


def join_syllables(rows):
    """Group hyphen-continued rows (same file, time order) into words; return per-row word text."""
    rows = sorted(rows, key=lambda r: r['start'])
    i = 0
    while i < len(rows):
        if rows[i]['breath']:
            rows[i]['word'] = '*inhale*'; rows[i]['word_rows'] = [rows[i]]; i += 1; continue
        group = [rows[i]]
        while group[-1]['core'].endswith('-') and i + 1 < len(rows) and not rows[i + 1]['breath']:
            i += 1
            group.append(rows[i])
        word = ''.join(g['core'].rstrip('-') for g in group)
        for g in group:
            g['word'] = word
            g['word_rows'] = group
        i += 1
    return rows


def phrase_words(text):
    return [norm(w) for w in re.split(r"[\s\-]+", text) if norm(w)]


def best_word_score(word, phrase):
    w = norm(word)
    if not w:
        return 0.0
    return max((difflib.SequenceMatcher(None, w, pw).ratio() for pw in phrase['words']), default=0.0)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--phrases', required=True)
    ap.add_argument('--syllables', nargs='+', required=True)
    ap.add_argument('--leaning', action='append', default=[], help='FILE=lead|backing, the file\'s declared leaning (tiebreak only)')
    ap.add_argument('--song-end', type=float, required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--derive-words', action='store_true')
    ap.add_argument('--match', type=float, default=0.75, help='word-in-phrase fuzzy threshold for placement')
    ap.add_argument('--fix', action='append', default=[], help='TYPO=CORRECT, exact row text (parens/hyphen included); the marker said typos are accidents')
    ap.add_argument('--fix-at', action='append', default=[], help='FILE:START=TEXT, replace the text of the row at that start time in that file (for a missing hyphen on a common word)')
    ap.add_argument('--add-phrase', action='append', default=[], help='START=TEXT|VOICE, a phrase row the marker forgot (a braid strand with syllables but no line); listed in the review')
    a = ap.parse_args()
    fixes = dict(item.split('=', 1) for item in a.fix)
    fix_at = {}
    for item in a.fix_at:
        where, _, text = item.rpartition('=')
        f, _, t = where.rpartition(':')
        fix_at[(os.path.basename(f), round(float(t), 3))] = text
    applied = []

    leaning = {}
    for item in a.leaning:
        f, _, v = item.partition('=')
        leaning[os.path.basename(f)] = v.strip().lower()

    # ---- phrases
    phrases = read_rows(a.phrases, with_end=False)
    for p in phrases:
        if p['text'] in fixes:
            applied.append(f"phrase {p['start']:.3f}: {p['text']!r} -> {fixes[p['text']]!r}"); p['text'] = fixes[p['text']]
        p['explicit_end'] = p['end'] if (p['end'] is not None and p['end'] > p['start'] + 1e-6) else None
        p['words'] = phrase_words(p['text'])
    for item in a.add_phrase:
        t, _, rest = item.partition('=')
        text, _, voice = rest.partition('|')
        phrases.append({'start': float(t), 'end': None, 'text': text.strip(), 'src': 'added', 'srcline': 0, 'explicit_end': None, 'words': phrase_words(text), 'forced_voice': voice.strip().lower()})
        applied.append(f'phrase ADDED at {float(t):.3f}: {text.strip()!r} ({voice.strip() or "voice unmarked"})')
    phrases.sort(key=lambda p: (p['start'], p['srcline']))
    for i, p in enumerate(phrases, 1):
        p['line'] = i

    # ---- syllables
    syls = []
    for f in a.syllables:
        rows = read_rows(f, with_end=True)
        for r in rows:
            if r['text'] in fixes:
                applied.append(f"{r['src']} {r['start']:.3f}: {r['text']!r} -> {fixes[r['text']]!r}"); r['text'] = fixes[r['text']]
            key = (r['src'], round(r['start'], 3))
            if key in fix_at:
                applied.append(f"{r['src']} {r['start']:.3f}: {r['text']!r} -> {fix_at[key]!r} (positional)"); r['text'] = fix_at[key]
            t = r['text']
            r['behind'] = t.startswith('(') and t.endswith(')')
            r['core'] = t.strip('()').strip()
            r['breath'] = bool(BREATH.match(t))
        syls += join_syllables(rows)
    syls.sort(key=lambda r: r['start'])

    # ---- pass 1: provisional extents from explicit ends or next overall onset (upper bound)
    for i, p in enumerate(phrases):
        nxt = phrases[i + 1]['start'] if i + 1 < len(phrases) else a.song_end
        p['ub'] = p['explicit_end'] or max(nxt, p['start'] + 0.01)

    def candidates(t):
        # phrases that have started and could still be sounding: the last two distinct onsets <= t,
        # plus any phrase with an explicit end covering t
        started = [p for p in phrases if p['start'] <= t + 0.5]  # hand marks: a syllable may sit a little before its phrase's onset
        out = []
        for p in started:
            if p['explicit_end'] and t < p['explicit_end'] + 1e-6:
                out.append(p)
        onsets = sorted({p['start'] for p in started}, reverse=True)[:2]
        for p in started:
            if p['start'] in onsets and p not in out:
                out.append(p)
        return out

    review = []

    def place(provisional_voice):
        """Walk each file in time order; a phrase's words are consumed in order. Returns tie notes."""
        notes = []
        cursor = {}
        fed = {}  # (file, line) -> count placed so far, for continuity
        for x in syls:
            x['tie'] = None
        for f in sorted({x['src'] for x in syls}):
            for s_ in [x for x in syls if x['src'] == f and not x['breath']]:
                if s_ is not s_['word_rows'][0]:
                    s_['phrase'] = s_['word_rows'][0]['phrase']; s_['score'] = s_['word_rows'][0]['score']; continue
                cands = candidates(s_['start'])
                w = norm(s_['word'])
                scored = []
                for p in cands:
                    k = (f, p['line'])
                    ci = cursor.get(k, 0)
                    if ci >= len(p['words']):
                        seq = 0.0  # this phrase has used all its words; it does not bid on sequence
                    else:
                        window = p['words'][ci:ci + 2]
                        seq = max((difflib.SequenceMatcher(None, w, pw).ratio() for pw in window), default=0.0)
                    anywhere = best_word_score(s_['word'], p)
                    scored.append((seq + 0.5 * anywhere, seq, anywhere, p))
                scored.sort(key=lambda x: -x[0])
                if not scored:
                    s_['phrase'] = None; notes.append(f"UNPLACED  {s_['start']:8.3f} {s_['text']!r} ({s_['src']})"); continue
                top = scored[0][0]
                tied = [q for sc_, _, _, q in scored if abs(sc_ - top) < 0.05]
                p = tied[0]
                if len(tied) > 1:
                    lean = leaning.get(f)
                    by_voice = [q for q in tied if provisional_voice.get(q['line']) == lean] if lean else []
                    by_cont = sorted(tied, key=lambda q: -fed.get((f, q['line']), 0))
                    if by_voice:
                        p = by_voice[0]; how = 'voice guess'
                    elif fed.get((f, by_cont[0]['line']), 0) > 0:
                        p = by_cont[0]; how = 'file continuity'
                    else:
                        how = 'first candidate'
                    s_['tie'] = tied
                    notes.append(f"TIE -> by {how}  {s_['start']:8.3f} {s_['text']!r} -> line {p['line']} {p['text']!r} (candidates {[q['line'] for q in tied]}, file {f})")
                s_['phrase'] = p
                anywhere = next(an for sc_, _, an, q in scored if q is p)
                s_['score'] = anywhere
                k = (f, p['line']); ci = cursor.get(k, 0)
                hit = next((n for n in range(ci, min(ci + 2, len(p['words']))) if difflib.SequenceMatcher(None, w, p['words'][n]).ratio() >= a.match), None)
                if hit is not None:
                    cursor[k] = hit + 1
                fed[k] = fed.get(k, 0) + 1
                if anywhere < a.match:
                    notes.append(f"CHECK SPELLING / PLACEMENT  {s_['start']:8.3f} {s_['text']!r} -> line {p['line']} {p['text']!r}  (best match {anywhere:.2f}, from {s_['src']})")
        return notes

    def guess_voices():
        out = {}
        for p in phrases:
            votes = {}
            for x in syls:
                if x.get('phrase') is p and not x['breath'] and leaning.get(x['src']):
                    votes[leaning[x['src']]] = votes.get(leaning[x['src']], 0) + 1
            if votes:
                out[p['line']] = max(votes, key=votes.get)
        return out

    place({})
    prov = guess_voices()
    review += place(prov)
    for s in syls:
        if s['breath']:
            # with the previous syllable in the same file, else the next
            prev = [x for x in syls if x['src'] == s['src'] and not x['breath'] and x['start'] <= s['start']]
            nxt = [x for x in syls if x['src'] == s['src'] and not x['breath'] and x['start'] > s['start']]
            s['phrase'] = (prev[-1] if prev else (nxt[0] if nxt else None)) and (prev[-1]['phrase'] if prev else nxt[0]['phrase'])
            s['tie'] = None

    # syllables are ground truth: a phrase's onset snaps to its first syllable when that sits earlier
    for p in phrases:
        firsts = [x['start'] for x in syls if x.get('phrase') is p and not x['breath']]
        if firsts and min(firsts) < p['start'] - 1e-3:
            review.append(f"SNAP line {p['line']} {p['text']!r} onset {p['start']:.3f} -> {min(firsts):.3f} (its first syllable)")
            p['start'] = min(firsts)

    # ---- pass 2: voices from the files (majority), then ends by the next phrase of the SAME voice
    for p in phrases:
        mine = [x for x in syls if x.get('phrase') is p]
        p['extent_end'] = max([x['end'] for x in mine], default=p['ub'])
        votes = {}
        for x in mine:
            if not x['breath'] and leaning.get(x['src']):
                votes[leaning[x['src']]] = votes.get(leaning[x['src']], 0) + 1
        if votes:
            p['voice'] = p.get('forced_voice') or max(votes, key=votes.get); p['voice_note'] = f"from files: {votes}" + (' (voice given with --add-phrase)' if p.get('forced_voice') else '')
        else:
            p['voice'] = ''; p['voice_note'] = 'no syllables placed; voice left blank'
    for p in phrases:
        later = [q for q in phrases if q['voice'] == p['voice'] and q['start'] > p['start'] + 1e-6]
        p['end'] = p['explicit_end'] or (later[0]['start'] if later else a.song_end)
    for v in sorted({p['voice'] for p in phrases}):
        same = sorted([p for p in phrases if p['voice'] == v], key=lambda p: p['start'])
        for prev, nxt in zip(same, same[1:]):
            if prev['extent_end'] > nxt['start'] + 0.05:
                review.append(f"OVERLAP within voice {v or '(blank)'}: line {prev['line']} {prev['text']!r} still sounds at {prev['extent_end']:.3f} when line {nxt['line']} {nxt['text']!r} starts at {nxt['start']:.3f}; a syllable is probably placed on the wrong line")

    # ---- rows
    out = []
    for p in phrases:
        out.append(('phrase', p['voice'], p['start'], p['end'], p['line'], p['text']))
    for s in syls:
        p = s['phrase']
        if p is None:
            continue
        v = leaning.get(s['src'], '')  # voice = the track's default; the parentheses in the text are the behind signal (format spec)
        if s['breath']:
            text = '(*inhale*)' if s['behind'] else '*inhale*'
            out.append(('breath', v, s['start'], s['end'], p['line'], text))
        else:
            out.append(('syllable', v, s['start'], s['end'], p['line'], s['text']))
    if a.derive_words:
        seen = set()
        for s in syls:
            if s['breath'] or s['phrase'] is None or id(s['word_rows'][0]) in seen:
                continue
            seen.add(id(s['word_rows'][0]))
            g = s['word_rows']
            text = ''.join(x['text'].rstrip(')').lstrip('(').rstrip('-') for x in g)
            if all(x['behind'] for x in g):
                text = '(' + text + ')'
            out.append(('word', '', g[0]['start'], g[-1]['end'], s['phrase']['line'], text))
    out.sort(key=lambda r: (r[2], {'phrase': 0, 'word': 1, 'syllable': 2, 'breath': 2}[r[0]], r[4]))

    buf = io.StringIO()
    w = csv.writer(buf, delimiter='\t', lineterminator='\n', quoting=csv.QUOTE_NONE, escapechar='\\')
    w.writerow(['type', 'voice', 'start', 'end', 'line', 'text'])
    for t, v, s_, e, line, text in out:
        w.writerow([t, v, f'{s_:.3f}', f'{e:.3f}', line, text])
    with open(a.out, 'w', encoding='utf-8', newline='') as fh:
        fh.write(buf.getvalue())

    rev = os.path.splitext(a.out)[0] + '_REVIEW.txt'
    with open(rev, 'w', encoding='utf-8', newline='\n') as fh:
        fh.write('# Review list from lyrics_marks_to_unified.py. Everything here is a guess for the marker to confirm or overrule in the .tsv.\n\n')
        if applied:
            fh.write('## Typo fixes applied (the marker said typos are accidents; mark files untouched)\n')
            fh.writelines(l + '\n' for l in applied)
            fh.write('\n')
        fh.write('## Phrase voice guesses (majority of the syllable files that fed each phrase, by their declared leaning). Syllable and breath rows carry their file leaning as voice (Em, 2026-12-21); correct any row that is wrong.' + chr(10))
        for p in phrases:
            fh.write(f"line {p['line']:>3}  {p['voice']:8} {p['start']:8.3f}-{p['end']:8.3f}  {p['text']}   [{p['voice_note']}]\n")
        fh.write('\n## Possible missing phrase rows (syllables from the other voice\'s file landed inside this phrase: a braid strand with no row of its own?)\n')
        anyms = False
        for p in phrases:
            mine = [x for x in syls if x.get('phrase') is p and not x['breath'] and leaning.get(x['src']) and leaning[x['src']] != p['voice']]
            if mine:
                anyms = True
                fh.write(f"line {p['line']:>3} ({p['voice']}) {p['text']!r}: " + ' '.join(f"{x['text']}@{x['start']:.1f}" for x in mine) + '\n')
        if not anyms:
            fh.write('(none)\n')
        fh.write('\n## Placements that needed a tiebreak, scored low, or failed\n')
        fh.writelines(l + '\n' for l in review) if review else fh.write('(none)\n')
        nb = sum(1 for s in syls if s['breath'])
        fh.write(f"\n## Counts: phrases {len(phrases)}; syllable rows {len(syls) - nb}; breath rows {nb}; words (joined) {len({id(s['word_rows'][0]) for s in syls if not s['breath']})}\n")
        if a.derive_words:
            fh.write('word rows in the .tsv are DERIVED by joining syllables on the hyphen (flag per spec principle 1).\n')
    print(f'wrote {len(out)} rows to {a.out}; review in {rev}; review items {len(review)}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
