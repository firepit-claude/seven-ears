import concurrent.futures
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import seven_ears_first_listen as fl

SR = 22050


def tone(seconds, hz=220, amp=0.1):
    return amp * np.sin(2 * np.pi * hz * np.arange(round(SR * seconds)) / SR)


class FirstListenTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'session.sqlite'

    def prepare(self, x=None):
        fl.prepare_signal(tone(10.2) if x is None else x, SR, self.path,
                          seconds=5, metadata={'title': 'HIDDEN ENDING'})

    def test_different_futures_cannot_change_first_packet(self):
        prefix = tone(5)
        self.prepare(np.concatenate([prefix, tone(5, 330, 0.001)]))
        other = Path(self.tmp.name) / 'other.sqlite'
        fl.prepare_signal(np.concatenate([prefix, np.ones(SR * 12)]), SR, other, seconds=5)
        a, b = fl.next_passage(self.path), fl.next_passage(other)
        self.assertEqual(a, b)
        self.assertNotIn('HIDDEN', fl.encode(a))
        self.assertNotIn('metadata', a)
        self.assertNotIn('total', a)

    def test_card_exposes_existing_passage_detail(self):
        self.prepare(tone(5))
        card = fl.next_passage(self.path)['card']
        self.assertIn('Band balance: low ', card)
        self.assertIn('Dynamics:', card)
        self.assertIn('Activity:', card)

    def test_adaptive_holds_steady_audio_to_maximum(self):
        fl.prepare_signal(tone(65), SR, self.path, adaptive=True)
        first = fl.next_passage(self.path)
        self.assertEqual((first['start_s'], first['end_s']), (0.0, 30.0))
        while not fl.next_passage(self.path).get('complete'):
            packet = fl.next_passage(self.path)
            fl.save_note(self.path, packet['token'], 'Observed.')
        self.assertEqual(fl.finish(self.path)['metadata']['passage_mode'],
                         'adaptive-15-30-causal')

    def test_adaptive_closes_after_encountered_change(self):
        x = np.concatenate([tone(15, 220, 0.02), tone(25, 880, 0.2)])
        fl.prepare_signal(x, SR, self.path, adaptive=True)
        first = fl.next_passage(self.path)
        self.assertEqual((first['start_s'], first['end_s']), (0.0, 20.0))

    def test_adaptive_keeps_near_silent_fade_with_passage(self):
        x = np.concatenate([tone(25, amp=0.1), tone(5, amp=0.0001)])
        fl.prepare_signal(x, SR, self.path, adaptive=True)
        first = fl.next_passage(self.path)
        self.assertEqual((first['start_s'], first['end_s']), (0.0, 30.0))

    def test_adaptive_boundary_does_not_depend_on_later_audio(self):
        prefix = tone(30)
        self.prepare(np.concatenate([prefix, tone(30, 330, 0.01)]))
        fixed = fl.next_passage(self.path)
        other = Path(self.tmp.name) / 'adaptive.sqlite'
        fl.prepare_signal(np.concatenate([prefix, tone(30, 990, 0.8)]), SR,
                          other, adaptive=True)
        adaptive = fl.next_passage(other)
        self.assertEqual(adaptive['end_s'], 30.0)
        self.assertEqual(adaptive['measurements'], fl.measure(prefix, SR))
        self.assertEqual(fixed['start_s'], adaptive['start_s'])

    def test_restart_replays_and_note_retry_does_not_skip(self):
        self.prepare()
        first = fl.next_passage(self.path)
        self.assertEqual(first, fl.next_passage(self.path))
        with self.assertRaises(fl.ListenError):
            fl.finish(self.path)
        with self.assertRaises(fl.ListenError):
            fl.save_note(self.path, first['token'], ' ')
        fl.save_note(self.path, first['token'], 'I expect a return.')
        second = fl.next_passage(self.path)
        fl.save_note(self.path, first['token'], 'I expect a return.')
        self.assertEqual(second, fl.next_passage(self.path))
        with self.assertRaises(fl.ListenError):
            fl.save_note(self.path, first['token'], 'Actually I knew the ending.')
        self.assertEqual(len(fl.journal(self.path)), 1)

    def test_finish_waits_for_final_note_and_preserves_order(self):
        self.prepare()
        for i in range(1, 4):
            packet = fl.next_passage(self.path)
            with self.assertRaises(fl.ListenError):
                fl.finish(self.path)
            fl.save_note(self.path, packet['token'], f'Impression {i}')
        self.assertTrue(fl.next_passage(self.path)['complete'])
        final = fl.finish(self.path)
        self.assertEqual(final['metadata']['title'], 'HIDDEN ENDING')
        self.assertEqual([r['note'] for r in final['journal']],
                         ['Impression 1', 'Impression 2', 'Impression 3'])
        self.assertAlmostEqual(final['journal'][-1]['end_s'], 10.2)

    def test_unseen_token_rejected(self):
        self.prepare()
        db = fl.connect(self.path)
        token = db.execute('SELECT token FROM passages WHERE id=2').fetchone()[0]
        db.close()
        with self.assertRaises(fl.ListenError):
            fl.save_note(self.path, token, 'skip ahead')
        with self.assertRaises(fl.ListenError):
            fl.save_note(self.path, 'unknown', 'skip ahead')

    def test_concurrent_retry_is_one_note(self):
        self.prepare()
        packet = fl.next_passage(self.path)
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: fl.save_note(self.path, packet['token'], 'same note'), range(4)))
        self.assertTrue(all(r == results[0] for r in results))
        self.assertEqual(len(fl.journal(self.path)), 1)
        self.assertEqual(fl.next_passage(self.path)['passage_id'], 2)

    def test_no_overwrite_and_private_permissions(self):
        self.prepare()
        before = self.path.read_bytes()
        with self.assertRaises(fl.ListenError):
            self.prepare()
        self.assertEqual(before, self.path.read_bytes())
        self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o600)

    def test_failed_publish_leaves_no_session(self):
        with patch.object(fl.os, 'link', side_effect=OSError('interrupted')):
            with self.assertRaises(OSError):
                self.prepare(tone(0.1))
        self.assertFalse(self.path.exists())
        self.assertEqual(list(Path(self.tmp.name).iterdir()), [])

    def test_silence_short_tail_and_invalid_input(self):
        for samples in [np.zeros(1), tone(0.01), np.zeros(SR * 6)]:
            path = Path(self.tmp.name) / f'{len(samples)}.sqlite'
            fl.prepare_signal(samples, SR, path, seconds=5)
            while True:
                packet = fl.next_passage(path)
                if packet.get('complete'):
                    break
                self.assertNotIn('NaN', fl.encode(packet))
                fl.save_note(path, packet['token'], 'Little evidence.')
            self.assertTrue(fl.finish(path)['complete'])
        for x in [[], [float('nan')], [[1, 2]]]:
            with self.assertRaises(fl.ListenError):
                fl.prepare_signal(x, SR, self.path)
        for seconds in [0, -1, float('nan'), float('inf')]:
            with self.assertRaises(fl.ListenError):
                fl.prepare_signal(tone(1), SR, self.path, seconds=seconds)

    def test_lyrics_land_in_window_and_stay_blind(self):
        lrc = ("[ti:HIDDEN TITLE]\n[ar:Nobody]\n"
               "[00:01.00] first line\n[00:06.00] second line\n")
        lyrics = fl.parse_lrc(lrc)
        self.assertEqual([t for _, t in lyrics], ['first line', 'second line'])
        fl.prepare_signal(tone(10), SR, self.path, seconds=5, lyrics=lyrics)
        p1 = fl.next_passage(self.path)
        self.assertEqual([l['text'] for l in p1['lyrics']], ['first line'])
        self.assertNotIn('second line', fl.encode(p1))
        self.assertNotIn('HIDDEN', fl.encode(p1))
        self.assertIn('first line', p1['card'])
        self.assertIn('Words whose timing', p1['card'])
        fl.save_note(self.path, p1['token'], 'noted')
        p2 = fl.next_passage(self.path)
        self.assertEqual([l['text'] for l in p2['lyrics']], ['second line'])

    def test_lyrics_line_carries_motion_over_its_span(self):
        lyrics = fl.parse_lrc("[00:00.50] held\n[00:09.00] end\n")
        fl.prepare_signal(tone(10), SR, self.path, seconds=20, lyrics=lyrics)
        held = fl.next_passage(self.path)['lyrics'][0]
        self.assertAlmostEqual(held['duration_s'], 8.5, places=1)
        self.assertGreater(len(held['motion']), 1)
        self.assertTrue(all('rms_dbfs' in m for m in held['motion']))

    def test_no_lyrics_leaves_packet_and_card_unchanged(self):
        fl.prepare_signal(tone(10), SR, self.path, seconds=5)
        p = fl.next_passage(self.path)
        self.assertNotIn('lyrics', p)
        self.assertNotIn('Words', p['card'])


if __name__ == '__main__':
    unittest.main()


class StagerNoteTests(unittest.TestCase):
    """The stager's part of the priming slot: sealed at prepare, never in a packet, revealed at finish."""

    def test_sealed_until_finish(self):
        import json as _json, os as _os, tempfile as _tf
        path = Path(_tf.mkdtemp()) / 'stager.sqlite'
        fl.prepare_signal(tone(10.2), SR, path, metadata={'source_name': 'x.wav', 'stager_note': 'this is the one my grandmother played'})
        p = fl.next_passage(path)
        self.assertNotIn('grandmother', _json.dumps(p))
        fl.save_note(path, p['token'], 'a note')
        while not p.get('complete'):
            p = fl.next_passage(path)
            if p.get('complete'):
                break
            self.assertNotIn('grandmother', _json.dumps(p))
            fl.save_note(path, p['token'], 'a note')
        out = fl.finish(path)
        self.assertEqual(out['metadata']['stager_note'], 'this is the one my grandmother played')

    def test_setting_rides_with_first_packet_only_and_marks_primed(self):
        import json as _json, tempfile as _tf
        path = Path(_tf.mkdtemp()) / 'setting.sqlite'
        fl.prepare_signal(tone(10.2), SR, path, seconds=5, metadata={'source_name': 'x.wav', 'setting': 'in a car at speed', 'primed': True})
        p1 = fl.next_passage(path)
        self.assertEqual(p1.get('setting'), 'in a car at speed')
        self.assertTrue(p1['card'].startswith('Setting, from the person who staged this'))
        fl.save_note(path, p1['token'], 'a note')
        p2 = fl.next_passage(path)
        self.assertNotIn('setting', p2)
        self.assertNotIn('car at speed', _json.dumps(p2))
        fl.save_note(path, p2['token'], 'a note')
        p = p2
        while not p.get('complete'):
            p = fl.next_passage(path)
            if not p.get('complete'):
                fl.save_note(path, p['token'], 'a note')
        self.assertTrue(fl.finish(path)['metadata']['primed'])
