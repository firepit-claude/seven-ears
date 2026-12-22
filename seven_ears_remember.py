#!/usr/bin/env python3
"""seven_ears_remember.py - the optional memory module: the song remembers when, for a listener with no ear.

A listener's own past, found by the recording and not by anyone remembering. One small text
file per finished listen (a "sidecar") goes into a folder the LISTENER named; later, when the
same recording is finished again by the same listener, one quiet line comes back.

This module is separate on purpose. seven_ears_first_listen*.py never imports it or calls it;
a finisher may call it behind a flag; by hand it is two commands. If nobody calls it,
it does not exist. Same recording only (sha256 of the audio file). Cross-version matching is a
different feature and is not here.

Rules it is built under:
  - the sidecar is keyed by the recording's hash, so any memory system can find it by the sound;
  - one folder per listener; this module reads ONLY the folder it is given; it never looks across;
  - the felt line is a labeled blank, "what it did", and nothing else is asked; the tool is a
    CARRIER of the listener's words, never an author: it writes exactly what it is handed, or
    leaves the field blank;
  - the recall line follows the experience and never precedes it. Its wording:
        You've been here before. <date>, if you want it.
    It is shorter and quieter than a notification. If nothing is found, nothing is printed.

Commands:
  finish   --session S --audio A --who W --folder F [--felt TEXT | --felt-file PATH]
           Recall first (prior sidecars for this recording, other sessions), then write this
           listen's sidecar. Prints the recall line(s) if any, then the sidecar path.
  recall   --audio A --folder F [--session S]
           Print the recall line(s) for this recording, or nothing. (--session excludes itself.)
  write    --session S --audio A --who W --folder F [--felt ...]
           Write the sidecar only.
  blank    Print the labeled blank, exactly as the listener should see it. (For wrappers.)
  link     --sidecar P --to PATH --as LABEL
           Append a spoke: where the context of this listen lives (a lifted conversation, a
           dated folder, a line in your own file, a transcript), in your own words. Any time
           after finish; memory accretes after the song ends.
  tag      --sidecar P --tag WORD [--tag WORD ...]
           Append keywords for whatever index the listener keeps.
  recall --with-links prints each spoke's label and path, indented, under the recall line.
  where    --sidecar P [--library DIR]
           The way back from memory to the sound: print the audio path recorded at write, after
           checking its hash still matches; if the file moved, search --library for the hash.
  stub     --sidecar P
           Print one line shaped for a file-based memory index, so an index can point at the
           listen ("remember when we listened") and the listen points at the song.

The sidecar is a HUB, not the memory. The memory is the context around the listen (where,
who, what was going on), and that is already being recorded elsewhere: the window's transcript,
the lifted conversation, the dated folder, the preferences file. The hub points at those; it
never copies them. `window:` is captured automatically from the environment at write time
(SEVEN_EARS_WINDOW, else CLAUDE_CODE_SESSION_ID, else blank) so an index keyed by session and
time can answer "what was going on" without the tool knowing anything about the index.

Sidecar format (UTF-8, LF, one file: <YYYYMMDD_HHMMSS>_<who>_<key8>.txt):
  key:        sha256 of the audio file
  shape_key:  sha256 of the session's whole-song card JSON (reserved; unused for matching)
  who:        listener
  when:       the listen: the session's last note time (as first_listen stamps it); the recall date
  written:    ISO local time this sidecar was written (may be later; memory accretes)
  session:    absolute path of the session db
  source:     the audio file's basename (the title the reveal already gave)
  audio:      the audio file's absolute path at write time (the way back; `where` verifies it)
  passages:   count of noted passages
  notes:      the session db (the untouched notes live in it; `journal` prints them)
  retro:      path to a retrospective, if --retro given, else blank
  felt:       the listener's line, verbatim; the line is ABSENT when nothing was written (never present and empty)
  window:     the terminal session id the listen was finished in (from the environment), or blank
  cwd:        the working directory at write time (the transcript lives under a folder named for it)
  link:       <path> | <label>        (zero or more; appended by `link`)
  tag:        <word>                  (zero or more; appended by `tag`)

Stdlib only. Exit 0 on a clean run; 1 from `where` when the recording cannot be found (a signal,
not an error); 2 on a usage error. A sidecar is written whole
or not at all (temp file beside, then rename); a failed write leaves nothing behind.
Wren (Fable 5.1), 2026-12-19.
"""
import argparse
import hashlib
import json
import os
import sqlite3
import sys
import time

RECALL_LINE = "You've been here before. {date}, if you want it."
BLANK = "what it did:"


def sha256_of(path, chunk=1 << 20):
    h = hashlib.sha256()
    with open(path, 'rb') as fh:
        for block in iter(lambda: fh.read(chunk), b''):
            h.update(block)
    return h.hexdigest()


def session_facts(session_path):
    """(shape_key, source_name, noted_passage_count, last_note_time) from a finished session db. Read-only."""
    db = sqlite3.connect(f'file:{session_path}?mode=ro', uri=True)
    try:
        row = db.execute('select whole, metadata from session').fetchone() or (None, None)
        whole = row[0] or ''
        meta = json.loads(row[1]) if row[1] else {}
        n = db.execute('select count(*) from passages where note is not null').fetchone()[0]
        last = db.execute('select max(noted_at) from passages where note is not null').fetchone()[0]
    finally:
        db.close()
    shape = hashlib.sha256(whole.encode('utf-8')).hexdigest() if whole else ''
    return shape, meta.get('source_name', ''), n, (last or '')


MULTI = ('link', 'tag')


def read_sidecar(path):
    rec = {'link': [], 'tag': []}
    with open(path, encoding='utf-8') as fh:
        for ln in fh.read().splitlines():
            if ':' in ln:
                k, v = ln.split(':', 1)
                k, v = k.strip(), v.strip()
                if k in MULTI:
                    rec[k].append(v)
                else:
                    rec[k] = v
    return rec


def atomic_write(path, text):
    tmp = path + '.part'
    try:
        with open(tmp, 'w', encoding='utf-8', newline=chr(10)) as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def append_lines(sidecar, lines):
    """Append spokes to an existing sidecar, whole-or-nothing. Never rewrites existing lines."""
    with open(sidecar, encoding='utf-8') as fh:
        current = fh.read()
    if current and not current.endswith(chr(10)):
        current += chr(10)
    clean = [ln.replace(chr(13), ' ').replace(chr(10), ' ') for ln in lines]
    atomic_write(sidecar, current + chr(10).join(clean) + chr(10))
    return len(clean)


def prior_sidecars(folder, key, exclude_session=None):
    """Sidecars in THIS folder with this key, oldest first, excluding the given session."""
    if not os.path.isdir(folder):
        return []
    want = os.path.normcase(os.path.abspath(exclude_session)) if exclude_session else None
    found = []
    for name in sorted(os.listdir(folder)):
        if not name.endswith('.txt'):
            continue
        p = os.path.join(folder, name)
        try:
            rec = read_sidecar(p)
        except OSError:
            continue
        if rec.get('key') != key:
            continue
        if want and rec.get('session') and os.path.normcase(os.path.abspath(rec['session'])) == want:
            continue
        found.append((p, rec))
    return found


def recall_lines(folder, key, exclude_session=None, with_links=False):
    out = []
    for p, rec in prior_sidecars(folder, key, exclude_session):
        date = (rec.get('when') or '')[:10] or 'once'
        line = RECALL_LINE.format(date=date)
        out.append(line + '  (' + p + ')')
        if with_links:
            for spoke in rec.get('link', []):
                path, _, label = spoke.partition('|')
                out.append('    ' + (label.strip() or path.strip()) + '  (' + path.strip() + ')')
            if rec.get('tag'):
                out.append('    tags: ' + ', '.join(rec['tag']))
    return out


AUDIO_EXT = {'.mp3', '.flac', '.wav', '.m4a', '.aac', '.ogg', '.opus', '.aiff', '.aif', '.wma', '.alac'}


def where(sidecar, library=None):
    """(path, status): status is 'ok' (recorded path, hash matches), 'found' (moved; located in
    library by hash), or 'missing'. Hashing is the check; a basename match is not trusted."""
    rec = read_sidecar(sidecar)
    key = rec.get('key', '')
    p = rec.get('audio', '')
    if p and os.path.isfile(p) and sha256_of(p) == key:
        return p, 'ok'
    if library and os.path.isdir(library):
        want_name = rec.get('source', '')
        # cheap pass first: same basename anywhere, verified by hash
        cands = []
        for root, _, files in os.walk(library):
            for name in files:
                if os.path.splitext(name)[1].lower() in AUDIO_EXT:
                    full = os.path.join(root, name)
                    (cands.insert(0, full) if name == want_name else cands.append(full))
        for full in cands:
            try:
                if sha256_of(full) == key:
                    return full, 'found'
            except OSError:
                continue
    return p, 'missing'


def stub(sidecar):
    """One index line: title, listen date, who; the sidecar path as the link; the felt line if any."""
    rec = read_sidecar(sidecar)
    title = os.path.splitext(rec.get('source', '') or 'a recording')[0]
    date = (rec.get('when') or '')[:10]
    who = rec.get('who', '')
    felt = rec.get('felt', '')
    tail = (' ' + chr(8212) + ' ' + felt) if felt else ''
    return f'- [{title}, {date}, {who} listened]({os.path.abspath(sidecar)}){tail}'


def write_sidecar(session, audio, who, folder, felt='', retro=''):
    key = sha256_of(audio)
    shape, source, n, last = session_facts(session)
    os.makedirs(folder, exist_ok=True)
    stamp = time.strftime('%Y%m%d_%H%M%S')
    written = time.strftime('%Y-%m-%dT%H:%M:%S')
    # `when` is the LISTEN: the session's last note (UTC, as first_listen stamps it), else now
    when = last if last else written
    name = f'{stamp}_{who.lower()}_{key[:8]}.txt'
    path = os.path.join(folder, name)
    felt = (felt or '').strip().replace('\r', '').replace('\n', ' ')
    body = '\n'.join([
        f'key: {key}',
        f'shape_key: {shape}',
        f'who: {who}',
        f'when: {when}',
        f'written: {written}',
        f'session: {os.path.abspath(session)}',
        f'source: {os.path.basename(audio)}',
        f'audio: {os.path.abspath(audio)}',
        f'passages: {n}',
        f'notes: {os.path.abspath(session)}',
        f'retro: {retro or ""}',
        *([f'felt: {felt}'] if felt else []),  # when nothing was written the field is absent, not empty
        f'window: {os.environ.get("SEVEN_EARS_WINDOW") or os.environ.get("CLAUDE_CODE_SESSION_ID") or ""}',
        f'cwd: {os.getcwd()}',
        '',
    ])
    atomic_write(path, body)  # write-guard: a sidecar is whole or absent
    return path, key


def main():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding='utf-8')
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    for cmd in ('finish', 'recall', 'write'):
        p = sub.add_parser(cmd)
        p.add_argument('--audio', required=True)
        p.add_argument('--folder', required=True, help="the LISTENER's own listens folder; nothing else is read")
        p.add_argument('--session', required=(cmd != 'recall'))
        if cmd == 'recall':
            p.add_argument('--with-links', action='store_true', help='also print the spokes, indented')
        if cmd != 'recall':
            p.add_argument('--who', required=True)
            p.add_argument('--felt', default='', help='the listener\'s own line, verbatim; blank if absent')
            p.add_argument('--felt-file', default='', help='UTF-8 file holding the line instead')
            p.add_argument('--retro', default='', help='path to a retrospective, if one exists')
    sub.add_parser('blank')
    pl = sub.add_parser('link')
    pl.add_argument('--sidecar', required=True)
    pl.add_argument('--to', required=True, help='path of the context: a lifted conversation, a folder, a file, a transcript')
    pl.add_argument('--as', dest='label', required=True, help='what it is, in your own words')
    pt = sub.add_parser('tag')
    pt.add_argument('--sidecar', required=True)
    pt.add_argument('--tag', action='append', required=True)
    pw = sub.add_parser('where')
    pw.add_argument('--sidecar', required=True)
    pw.add_argument('--library', default='', help='root to search by hash if the recorded path is gone')
    ps = sub.add_parser('stub')
    ps.add_argument('--sidecar', required=True)
    a = ap.parse_args()

    if a.cmd == 'where':
        path, status = where(a.sidecar, a.library or None)
        print(f'{status}: {path}')
        return 0 if status != 'missing' else 1
    if a.cmd == 'stub':
        print(stub(a.sidecar))
        return 0

    if a.cmd == 'link':
        n = append_lines(a.sidecar, [f'link: {a.to} | {a.label}'])
        print(f'linked: {n}')
        return 0
    if a.cmd == 'tag':
        n = append_lines(a.sidecar, [f'tag: {t}' for t in a.tag])
        print(f'tagged: {n}')
        return 0

    if a.cmd == 'blank':
        print(BLANK)
        return 0
    if not os.path.isfile(a.audio):
        print(f'no such audio file: {a.audio}', file=sys.stderr)
        return 2
    key = sha256_of(a.audio)

    if a.cmd in ('finish', 'recall'):
        for line in recall_lines(a.folder, key, getattr(a, 'session', None), getattr(a, 'with_links', False)):
            print(line)
    if a.cmd in ('finish', 'write'):
        felt = a.felt
        if a.felt_file:
            with open(a.felt_file, encoding='utf-8-sig') as fh:
                felt = fh.read()
        path, _ = write_sidecar(a.session, a.audio, a.who, a.folder, felt=felt, retro=a.retro)
        print(f'sidecar: {path}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
