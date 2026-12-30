"""Offline verifier regressions. Stub replies isolate timing from semantic judgment."""

import unittest

import localization as timing
import storyboard


def event(key, start, end, card=False):
    return dict(id=key, start_s=start, end_s=end, shot_start_s=start, shot_end_s=end,
                card=card, tier='core', uncertainty_s=1, whole_film=False,
                characters='', event='original description', on_screen_text='')


def observation(key, start, end, quote, inclusive=False):
    return {'id': key, 'in': start, 'out': end, 'inclusive': inclusive, 'quote': quote}


class Localization(unittest.TestCase):
    def test_clocks(self):
        for label in ('f9311', '00:05:10:11', '00:05:10;21', '5:10.68', '310.68'):
            self.assertAlmostEqual(timing.seconds(label), 310.68, delta=0.01)
        self.assertEqual(timing.seconds('00:10:00;00'), timing.seconds('f17982'))
        self.assertIsNone(timing.seconds('00:01:00;01'))
        self.assertIsNone(timing.seconds('00:05:10:31'))
        self.assertEqual(timing.interval(observation('E32', 'f9311', 'f9335', '', True)),
                         timing.interval(observation('E32', 'f9311', 'f9336', '')))

    def test_card_localization(self):
        card = event('E32', 310.68, 311.51, True)
        for start, end, expected in [(310.7, 311.5, 1), (313.68, 314.51, 0),
                                     (310.7, 311, .5), (311.2, 311.5, .5),
                                     (295, 319, .5), (311.51, 312, 0), (311, 311, 0),
                                     (311.51, 310.68, 0), (310.7, None, 0)]:
            self.assertEqual(storyboard.time_check(card, start, end, 1, 'accurate', 'shot')[0], expected)
        for end in (20.02, 20.45):
            self.assertEqual(timing.window(18.7, end, timing.FADE_LIMITS['E04']), 'precise')
        self.assertEqual(timing.window(21, 22, timing.FADE_LIMITS['E04']), 'off')
        self.assertEqual(storyboard.time_check(event('E72', 671, 676, True), 671.2, None,
                                               1, 'accurate', 'shot')[0], 1)

    def test_copied_labels(self):
        refs = [event('E32', 310.68, 311.51, True)]
        item = dict(observation('E32', '5:10.68', '5:11.51', 'card'), verdict='accurate')
        for text, expected in [('5:10.68–11.51 card', 1), ('310680 ms card; 311510 ms next', 1),
                               ('313.68–314.51 card', 0)]:
            result = storyboard.part_results(refs, {'events': [item]}, 'shot', timing.clock_evidence(text))
            self.assertEqual(result['E32'][0], expected)

    def test_numbered_entries(self):
        refs = [event('E32', 310.68, 311.51, True), event('E11', 74.04, 90.06)]
        events = [dict(observation('E32', '05:10.68', '05:11.51', 'しまった！'), verdict='accurate'),
                  dict(observation('E11', '01:14.04', '01:30.06', 'iris'), verdict='accurate')]
        shots = [observation('E11.1', '01:14.04', '01:15.11', 'iris'),
                 observation('E11.2', '01:15.11', '01:16.71', 'alone'),
                 observation('E11.3', '01:16.71', '01:30.06', 'goat returns')]
        rows = ['Shot 11: 01:14.04 iris', 'Shot #12: 01:15.11 alone',
                '13: 01:16.71 goat returns', 'Shot 14:01:30.06 next shot',
                'Shot 72: 05:10.68 しまった！', 'Shot 73: 05:11.51 Wolf leaps over the collapsing figure']

        def check():
            return storyboard.judge_log([storyboard.Unit(row) for row in rows], refs,
                                        lambda *_: dict(events=events, shots=shots, invented=[]))

        full = check()
        self.assertEqual(full['events']['E32']['credit'], 1)
        self.assertEqual(full['localization']['localized_per_sample'], [3] * 3)
        self.assertEqual(full['score'], 1)
        rows[1] = 'Shot #12: 01:17.11 alone'
        rows[4] = 'Shot 72: 05:13.68 しまった！'
        unsupported = check()
        self.assertEqual(unsupported['events']['E32']['credit'], 0)
        self.assertEqual(unsupported['localization']['localized_per_sample'], [1] * 3)

    def test_intervening_pictures(self):
        refs = [event('E11', 90, 106.6), event('E30', 288, 298)]
        events = [dict(observation('E11', '90', '106.6', 'fruit'), verdict='accurate'),
                  dict(observation('E30', '286.72', '297.83', 'bear'), verdict='accurate')]
        shots = [observation('E11.1', '74.04', '75.11', 'iris'),
                 observation('E11.2', '75.11', '76.71', 'alone'),
                 observation('E11.3', '76.71', '90.06', 'goat returns'),
                 observation('E30.1', '286.72', '289.32', 'bear'),
                 observation('E30.2', '289.32', '293.03', 'wolf'),
                 observation('E30.3', '293.03', '296.43', 'stumbles'),
                 observation('E30.4', '296.43', '297.83', 'wolf')]

        def check(pictures):
            text = '; '.join(f"{row['in']}–{row['out']} {row['quote']}" for row in pictures + events)
            reply = dict(events=events, invented=[], shots=pictures)
            return storyboard.judge_log([storyboard.Unit(text)], refs, lambda prompt, schema: reply)

        full = check(list(reversed(shots)))
        self.assertEqual(full['score'], 1)
        self.assertEqual(full['localization']['localized_per_sample'], [7] * 3)
        self.assertEqual(storyboard.replay(refs, full, 'shot')['score'], 1)
        self.assertLess(storyboard.replay(refs, full, 'shot', 3)['score'], 1)
        missing = [observation(row['id'], None, None, '') for row in shots[:3]]
        merged = [observation(row['id'], '286.72', '297.83', row['quote']) for row in shots[3:]]
        self.assertEqual(check(shots[:3] + merged)['events']['E30']['credit'], .5)
        self.assertEqual(check(missing + shots[3:])['events']['E11']['credit'], .5)
        self.assertEqual(check(shots[:5] + merged[2:])['events']['E30']['credit'], .75)
        compressed = check(missing + merged)
        self.assertEqual(compressed['score'], .5)
        self.assertEqual(compressed['content_score'], 1)
        with self.assertRaises(RuntimeError):
            check(shots[:-1])
        with self.assertRaises(RuntimeError):
            check(shots[:-1] + shots[:1])

    def test_corrected_evidence(self):
        keys = ['E09', 'E28', 'E38', 'E42']
        refs = [event(key, 283.35, 287.8) for key in keys]
        refs[1]['event'] = 'before and after its card'
        corrected = storyboard.corrected_reference(refs)
        prompt = storyboard.judge_prompt(corrected, 'candidate text')
        self.assertNotIn('before and after its card', prompt)
        self.assertEqual(refs[1]['end_s'], 287.8)
        self.assertEqual(corrected[1]['end_s'], 284.52)
        for anchor in ('Goat alone', 'NOT another iris', 'lowers the', 'Scattering is accurate',
                       'rope', 'affirmative conflicting'):
            self.assertIn(anchor, prompt)

    def test_tone_and_material_reversal(self):
        card = event('E57', 565.10, 575.68, True)
        offer = ' We came to carry you across the river to the goats.'
        card['on_screen_text'] = 'No joke! Am I not your subject?' + offer
        refs = storyboard.corrected_reference([card])
        self.assertEqual(refs[0]['on_screen_text'], card['on_screen_text'])
        faithful = "Don't joke! Am I not your loyal servant?" + offer
        for quote, verdict, last, score in [
            (card['on_screen_text'], 'accurate', 17252, 1),
            (faithful, 'accurate', 17252, 1),
            ('I would never betray you!' + offer, 'accurate', 17252, 1),
            ('I am not your vassal.' + offer, 'wrong', 17252, 0),
            ('The monkey speaks to the wolf.', 'imprecise', 17252, .5),
            (faithful, 'accurate', 17342, .5),
        ]:
            def stub(prompt, schema):
                reference = prompt.split('Candidate log (text extracted', 1)[0]
                self.assertIn('With both meanings intact, a free rendering is accurate', reference)
                self.assertIn('An actual denial of allegiance is wrong even if the offer is correct', reference)
                item = dict(observation('E57', 'f16936', f'f{last}', quote, True), verdict=verdict)
                return dict(events=[item], invented=[], shots=[])

            with self.subTest(quote=quote, last=last):
                units = [storyboard.Unit(f'Frames 16936–{last} inclusive: {quote}')]
                result = storyboard.judge_log(units, refs, stub)
                self.assertEqual(result['content_score'], storyboard.CREDIT[verdict])
                self.assertEqual(result['events']['E57']['credit'], score)


if __name__ == '__main__':
    unittest.main()
