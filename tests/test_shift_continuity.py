from copy import deepcopy
from dataclasses import replace

from valvebench.domain import InputError
from valvebench.engine import ValveDesk
from valvebench.depot_issue.service import replay_summary
from tests.runtime_data import CaseData


def unrelated_release(expected_cursor, effective, demo):
    """A re-edition that only adds a record not live at the query time."""
    records = [dict(row) for row in demo['initial']['records']]
    records.append({
        'id': 'future-unrelated', 'label': 'spare widget Z9', 'group': 'ball',
        'text': 'spare widget', 'tags': [], 'roles': [],
        'begin': effective + 1060, 'until': 21600, 'updated': effective + 1060,
        'meta': {'profiles': ['thread-99'], 'range': [0, 5], 'pressure_bar': 5,
                 'part_no': 'ZW-9', 'shelf': 'Z01', 'on_hand': 3,
                 'seals': ['NBR'], 'zone': 'dock'},
    })
    return {'expected_cursor': expected_cursor, 'effective': effective,
            'patch': {'records': records}}


class TestShiftContinuity(CaseData):
    def threaded(self, session, turn, **overrides):
        body = deepcopy(self.request)
        body.update({'session': session, 'turn': turn})
        body.update(overrides)
        return body

    def test_same_clue_retry_does_not_open_a_new_receipt(self):  # TRAP-61
        first = self.desk.decide(self.threaded('shift-a', 1), self.actor)
        retry = self.desk.decide(self.threaded('shift-a', 2), self.actor)
        self.assertEqual(retry['receipt'], first['receipt'])
        self.assertEqual(retry['scope_digest'], first['scope_digest'])

    def test_new_clue_in_same_shift_opens_a_new_receipt(self):  # TRAP-62
        first = self.desk.decide(self.threaded('shift-b', 1), self.actor)
        follow = self.desk.decide(
            self.threaded('shift-b', 2, limit=2), self.actor)
        self.assertNotEqual(follow['receipt'], first['receipt'])
        self.assertNotEqual(follow['clue_digest'], first['clue_digest'])

    def test_reedition_outside_scope_keeps_receipt_and_marks_unaffected(self):  # TRAP-63
        first = self.desk.decide(self.threaded('shift-c', 1), self.actor)
        self.desk.publish(unrelated_release(1, 11000, self.demo))
        retry = self.desk.decide(self.threaded('shift-c', 2), self.actor)
        self.assertEqual(retry['receipt'], first['receipt'])
        continuity = retry['release_continuity']
        self.assertEqual(continuity['continuity'], 'scope-unaffected')
        self.assertEqual(continuity['affected_areas'], [])
        self.assertEqual(continuity['cursor'], 2)

    def test_reedition_touching_requisition_forces_fresh_receipt(self):  # TRAP-64
        first = self.desk.decide(self.threaded('shift-d', 1), self.actor)
        chosen = self.demo['expected']['first']
        self.desk.publish({'expected_cursor': 1, 'effective': 11000,
                           'patch': {'changes': [
                               {'action': 'withdraw', 'id': chosen, 'at': 10990}]}})
        rechecked = self.desk.decide(self.threaded('shift-d', 2), self.actor)
        self.assertNotEqual(rechecked['receipt'], first['receipt'])
        continuity = rechecked['release_continuity']
        self.assertEqual(continuity['continuity'], 'recheck-required')
        self.assertIn('catalog-records', continuity['affected_areas'])
        # The withdrawn valve can never be re-issued from the old slip.
        issued = {item['id'] for item in rechecked['items']}
        self.assertNotIn(chosen, issued)

    def test_alias_reedition_is_detected_and_rechecked(self):
        first = self.desk.decide(self.threaded('shift-e', 1), self.actor)
        self.desk.publish(self.demo['incident'])
        rechecked = self.desk.decide(self.threaded('shift-e', 2), self.actor)
        self.assertNotEqual(rechecked['receipt'], first['receipt'])
        self.assertIn('alias-rules', rechecked['release_continuity']['affected_areas'])

    def test_retry_after_affected_change_settles_on_new_scope(self):
        self.desk.decide(self.threaded('shift-f', 1), self.actor)
        chosen = self.demo['expected']['first']
        self.desk.publish({'expected_cursor': 1, 'effective': 11000,
                           'patch': {'changes': [
                               {'action': 'withdraw', 'id': chosen, 'at': 10990}]}})
        fresh = self.desk.decide(self.threaded('shift-f', 2), self.actor)
        settled = self.desk.decide(self.threaded('shift-f', 3), self.actor)
        # Same clue on the new, now-current scope is idempotent again.
        self.assertEqual(settled['receipt'], fresh['receipt'])
        self.assertEqual(settled['release_continuity']['continuity'], 'scope-unaffected')

    def test_historical_replay_never_rewrites_the_shift_thread(self):  # TRAP-65
        self.desk.decide(self.threaded('shift-g', 1), self.actor)
        thread_cursor_before = self.desk.store.thread_cursor(self.actor.key, 'shift-g')
        # Operator replays an as-of view; it carries no session/turn.
        replay = self.desk.decide(
            deepcopy(self.request) | {'at': self.demo['clock']}, self.actor)
        self.assertEqual(replay['release_continuity']['continuity'], 'current-release')
        self.assertEqual(
            self.desk.store.thread_cursor(self.actor.key, 'shift-g'),
            thread_cursor_before)

    def test_thread_anchor_advances_across_midshift_reedition(self):
        self.desk.decide(self.threaded('shift-h', 1), self.actor)
        self.desk.publish(unrelated_release(1, 11000, self.demo))
        self.desk.decide(self.threaded('shift-h', 2), self.actor)
        self.desk.publish({'expected_cursor': 2, 'effective': 11000,
                           'patch': {'changes': [
                               {'action': 'withdraw', 'id': 'v-52', 'at': 10990}]}})
        third = self.desk.decide(self.threaded('shift-h', 3), self.actor)
        # Turn 3 still resolves the prior-turn anchor despite two re-editions.
        self.assertEqual(third['release_continuity']['current_cursor']
                         if 'current_cursor' in third['release_continuity']
                         else third['release_continuity']['cursor'], 3)

    def test_non_session_requests_are_independent_receipts(self):
        first = self.desk.decide(deepcopy(self.request), self.actor)
        second = self.desk.decide(deepcopy(self.request), self.actor)
        # Deterministic idempotency: identical request/release yields the same
        # receipt, but no conversation row is created.
        self.assertEqual(second['receipt'], first['receipt'])
        self.assertIsNone(self.desk.store.thread_cursor(self.actor.key, ''))


class TestBatchReleaseIntegrity(CaseData):
    def test_batch_summary_is_single_release(self):  # TRAP-66
        result = self.desk.batch([deepcopy(self.request),
                                  {'text': '?', 'context': self.request['context']}],
                                 self.actor)
        summary = result['reconciliation']
        self.assertTrue(summary['single_release'])
        self.assertEqual(summary['release_cursor'], 1)
        self.assertTrue(all(r['cursor'] == summary['release_cursor']
                            for r in result['results']))

    def test_summary_rejects_receipts_from_mixed_releases(self):
        first = self.desk.decide(deepcopy(self.request), self.actor)
        self.desk.publish(self.demo['incident'])
        second = self.desk.decide(deepcopy(self.request), self.actor)
        self.assertNotEqual(first['cursor'], second['cursor'])
        with self.assertRaisesRegex(InputError, 'multiple catalog releases'):
            replay_summary([first, second])

    def test_each_receipt_carries_one_release_provenance(self):
        receipt = self.desk.decide(deepcopy(self.request), self.actor)
        self.assertEqual(receipt['release_continuity']['cursor'], receipt['cursor'])
        self.assertTrue(receipt['audit']['generation_proven'])
        self.assertEqual(receipt['audit']['release_cursor'], receipt['cursor'])
