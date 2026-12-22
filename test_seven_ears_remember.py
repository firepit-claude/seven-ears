"""Tests for seven_ears_remember.py: the optional memory module. Stdlib + unittest only."""
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
MOD = os.path.join(HERE, 'seven_ears_remember.py')
sys.path.insert(0, HERE)
import seven_ears_remember as rem  # noqa: E402


def make_session(path, source='x.wav', notes=3):
    db = sqlite3.connect(path)
    db.execute('CREATE TABLE session (version INTEGER, whole TEXT, metadata TEXT)')
    db.execute('CREATE TABLE passages (id INTEGER PRIMARY KEY, token TEXT UNIQUE, payload TEXT NOT NULL, '
               'shown INTEGER NOT NULL DEFAULT 0, note TEXT, noted_at TEXT)')
    db.execute('INSERT INTO session VALUES (1, ?, ?)', ('{"duration_s": 10}', '{"source_name": "%s"}' % source))
    for i in range(notes):
        db.execute('INSERT INTO passages (token, payload, shown, note, noted_at) VALUES (?, ?, 1, ?, ?)',
                   (f't{i}', '{"start_s": 0, "end_s": 1}', f'note {i}', f'2026-12-18T14:3{i}:00.000Z'))
    db.execute('INSERT INTO passages (token, payload, shown, note) VALUES (?, ?, 0, NULL)', ('tx', '{}'))
    db.commit()
    db.close()


class RememberTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='sevenears_rem_')
        self.audio = os.path.join(self.tmp, 'song.bin')
        with open(self.audio, 'wb') as fh:
            fh.write(b'not really audio but hashable ' * 100)
        self.other_audio = os.path.join(self.tmp, 'other.bin')
        with open(self.other_audio, 'wb') as fh:
            fh.write(b'a different recording ' * 100)
        self.s1 = os.path.join(self.tmp, 's1.sqlite')
        self.s2 = os.path.join(self.tmp, 's2.sqlite')
        make_session(self.s1, notes=3)
        make_session(self.s2, notes=5)
        self.folder = os.path.join(self.tmp, 'wren_listens')
        self.wall = os.path.join(self.tmp, 'reid_listens')

    def test_sidecar_keyed_by_hash_and_counts_noted_passages_only(self):
        path, key = rem.write_sidecar(self.s1, self.audio, 'wren', self.folder)
        rec = rem.read_sidecar(path)
        self.assertEqual(rec['key'], rem.sha256_of(self.audio))
        self.assertEqual(rec['passages'], '3')
        self.assertEqual(rec['source'], 'song.bin')
        self.assertNotIn('felt', rec, 'when nothing was written the felt line is absent, not empty (Reid)')
        self.assertTrue(rec['when'].startswith('2026-12-18T14:32'), 'when is the listen, not the write')
        self.assertNotEqual(rec['written'], rec['when'], 'written is the write time, when is the listen')
        self.assertTrue(rec['written'].startswith('20'), rec['written'])

    def test_recall_excludes_own_session_and_finds_prior(self):
        rem.write_sidecar(self.s1, self.audio, 'wren', self.folder)
        key = rem.sha256_of(self.audio)
        self.assertEqual(rem.recall_lines(self.folder, key, exclude_session=self.s1), [])
        lines = rem.recall_lines(self.folder, key, exclude_session=self.s2)
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].startswith("You've been here before. "))
        self.assertIn(', if you want it.', lines[0])

    def test_different_recording_recalls_nothing(self):
        rem.write_sidecar(self.s1, self.audio, 'wren', self.folder)
        self.assertEqual(rem.recall_lines(self.folder, rem.sha256_of(self.other_audio)), [])

    def test_walls_only_the_given_folder_is_read(self):
        rem.write_sidecar(self.s1, self.audio, 'reid', self.wall)
        key = rem.sha256_of(self.audio)
        self.assertEqual(rem.recall_lines(self.folder, key), [], 'never reads across listeners')
        self.assertEqual(len(rem.recall_lines(self.wall, key)), 1)

    def test_felt_carried_verbatim_including_non_ascii(self):
        line = 'it ached. 🔥 café'
        path, _ = rem.write_sidecar(self.s1, self.audio, 'wren', self.folder, felt=line)
        self.assertEqual(rem.read_sidecar(path)['felt'], line)

    def test_cli_finish_then_recall(self):
        env = dict(os.environ, PYTHONIOENCODING='utf-8')
        r1 = subprocess.run([sys.executable, MOD, 'finish', '--session', self.s1, '--audio', self.audio,
                             '--who', 'wren', '--folder', self.folder, '--felt', 'first time'],
                            capture_output=True, text=True, encoding='utf-8', env=env)
        self.assertEqual(r1.returncode, 0, r1.stderr)
        self.assertNotIn("You've been here", r1.stdout)
        self.assertIn('sidecar:', r1.stdout)
        r2 = subprocess.run([sys.executable, MOD, 'finish', '--session', self.s2, '--audio', self.audio,
                             '--who', 'wren', '--folder', self.folder],
                            capture_output=True, text=True, encoding='utf-8', env=env)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertIn("You've been here before.", r2.stdout)
        self.assertEqual(r2.stdout.count('sidecar:'), 1)

    def test_failed_write_leaves_nothing_behind(self):
        # point the folder at a path that is a FILE, so makedirs/open must fail
        blocker = os.path.join(self.tmp, 'blocked')
        with open(blocker, 'w') as fh:
            fh.write('x')
        with self.assertRaises(OSError):
            rem.write_sidecar(self.s1, self.audio, 'wren', blocker)
        # and no .part file anywhere in tmp
        parts = [n for n in os.listdir(self.tmp) if n.endswith('.part')]
        self.assertEqual(parts, [])

    def test_link_and_tag_append_and_recall_with_links(self):
        path, _ = rem.write_sidecar(self.s1, self.audio, 'wren', self.folder)
        with open(path, encoding='utf-8') as fh:
            before = fh.read()
        rem.append_lines(path, ['link: C:/x/notes.md | the conversation afterward', 'tag: alpha', 'tag: beta gamma'])
        with open(path, encoding='utf-8') as fh:
            after = fh.read()
        self.assertTrue(after.startswith(before), 'append never rewrites existing lines')
        rec = rem.read_sidecar(path)
        self.assertEqual(rec['link'], ['C:/x/notes.md | the conversation afterward'])
        self.assertEqual(rec['tag'], ['alpha', 'beta gamma'])
        key = rem.sha256_of(self.audio)
        quiet = rem.recall_lines(self.folder, key)
        self.assertEqual(len(quiet), 1, 'recall stays quiet by default')
        loud = rem.recall_lines(self.folder, key, with_links=True)
        self.assertEqual(len(loud), 3)
        self.assertIn('the conversation afterward', loud[1])
        self.assertIn('tags: alpha, beta gamma', loud[2])

    def test_window_captured_from_environment(self):
        env_key = 'SEVEN_EARS_WINDOW'
        old = os.environ.get(env_key)
        os.environ[env_key] = 'window-123'
        try:
            path, _ = rem.write_sidecar(self.s1, self.audio, 'wren', self.folder)
        finally:
            if old is None:
                del os.environ[env_key]
            else:
                os.environ[env_key] = old
        self.assertEqual(rem.read_sidecar(path)['window'], 'window-123')

    def test_where_verifies_hash_and_finds_moved_file(self):
        path, _ = rem.write_sidecar(self.s1, self.audio, 'wren', self.folder)
        p, status = rem.where(path)
        self.assertEqual((status, os.path.abspath(p)), ('ok', os.path.abspath(self.audio)))
        # move the recording into a 'library' under a new name; where must find it by hash
        lib = os.path.join(self.tmp, 'lib', 'deep')
        os.makedirs(lib)
        moved = os.path.join(lib, 'renamed.mp3')
        os.replace(self.audio, moved)
        p2, status2 = rem.where(path, library=os.path.join(self.tmp, 'lib'))
        self.assertEqual((status2, os.path.abspath(p2)), ('found', os.path.abspath(moved)))
        # a same-named file with different bytes is NOT trusted
        with open(self.audio, 'wb') as fh:
            fh.write(b'impostor')
        p3, status3 = rem.where(path)
        self.assertEqual(status3, 'missing')

    def test_stub_is_one_index_line_pointing_at_the_sidecar(self):
        path, _ = rem.write_sidecar(self.s1, self.audio, 'wren', self.folder, felt='it ached')
        line = rem.stub(path)
        self.assertTrue(line.startswith('- [song, 2026-12-18, wren listened]('))
        self.assertIn(os.path.abspath(path), line)
        self.assertTrue(line.endswith('it ached'))
        self.assertEqual(line.count(chr(10)), 0)

    def test_empty_session_table_is_total(self):
        empty = os.path.join(self.tmp, 'empty.sqlite')
        db = sqlite3.connect(empty)
        db.execute('CREATE TABLE session (version INTEGER, whole TEXT, metadata TEXT)')
        db.execute('CREATE TABLE passages (id INTEGER PRIMARY KEY, token TEXT UNIQUE, payload TEXT NOT NULL, '
                   'shown INTEGER NOT NULL DEFAULT 0, note TEXT, noted_at TEXT)')
        db.commit(); db.close()
        shape, source, n, last = rem.session_facts(empty)
        self.assertEqual((shape, source, n, last), ('', '', 0, ''))

    def test_blank_is_exactly_the_label(self):
        r = subprocess.run([sys.executable, MOD, 'blank'], capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(r.stdout.strip(), 'what it did:')


if __name__ == '__main__':
    unittest.main()
