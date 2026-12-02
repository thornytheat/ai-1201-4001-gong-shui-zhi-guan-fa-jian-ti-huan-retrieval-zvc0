from copy import deepcopy
from dataclasses import replace

from valvebench.domain import InputError
from valvebench.shift_followup import service as followup
from valvebench.shift_followup.contracts import (
    anchor_for,
    anchor_clue,
    anchor_scope_digest,
    clue_identity,
    same_clue,
)
from tests.runtime_data import CaseData


class TestRequisitionScope(CaseData):
    def test_scope_digest_is_stable_for_identical_release(self):
        first = followup.requisition_scope(self.frame, self.query)
        second = followup.requisition_scope(self.frame, self.query)
        self.assertEqual(first.digest, second.digest)

    def test_unrelated_future_record_does_not_move_scope(self):
        before = followup.requisition_scope(self.frame, self.query)
        extra = deepcopy(self.frame.data)
        extra['records'] = extra['records'] + [{
            'id': 'not-yet-live', 'label': 'future widget', 'group': 'ball',
            'text': 'future widget', 'tags': [], 'roles': [],
            'begin': self.query.at + 3600, 'until': 21600, 'updated': self.query.at + 3600,
            'meta': {'profiles': ['thread-99'], 'range': [0, 5], 'pressure_bar': 5,
                     'part_no': 'ZW-9', 'shelf': 'Z01', 'on_hand': 3, 'seals': ['NBR'],
                     'zone': 'dock'},
        }]
        later = self.with_state(**extra)
        after = followup.requisition_scope(later, self.query)
        self.assertEqual(before.digest, after.digest)

    def test_withdrawing_a_visible_card_moves_scope(self):
        before = followup.requisition_scope(self.frame, self.query)
        chosen = self.demo['expected']['first']
        remaining = [row for row in self.frame.data['records'] if row['id'] != chosen]
        later = self.with_state(records=remaining)
        after = followup.requisition_scope(later, self.query)
        self.assertNotEqual(before.digest, after.digest)
        verdict = followup.assess_impact(self.frame, later, self.query)
        self.assertTrue(verdict.affected)
        self.assertEqual(verdict.continuity, 'recheck-required')
        self.assertIn('catalog-records', verdict.affected_areas)

    def test_alias_rule_change_is_attributed_to_alias_area(self):
        later = self.with_state(rules=[{
            'from': '蓝标 DN50', 'to': 'thread reducer',
            'begin': 10000, 'until': 15000,
        }])
        verdict = followup.assess_impact(self.frame, later, self.query)
        self.assertIn('alias-rules', verdict.affected_areas)
        self.assertTrue(verdict.affected)

    def test_impact_verdict_is_unaffected_when_scope_matches(self):
        verdict = followup.assess_impact(self.frame, self.frame, self.query)
        self.assertFalse(verdict.affected)
        self.assertEqual(verdict.continuity, 'scope-unaffected')
        self.assertEqual(verdict.affected_areas, ())


class TestTurnAnchor(CaseData):
    def test_anchor_round_trips_clue_and_scope(self):
        scope = followup.requisition_scope(self.frame, self.query)
        anchor = anchor_for(self.query, scope.digest)
        self.assertEqual(anchor_clue(anchor), clue_identity(self.query))
        self.assertEqual(anchor_scope_digest(anchor), scope.digest)

    def test_same_clue_detection(self):
        scope = followup.requisition_scope(self.frame, self.query)
        anchor = anchor_for(self.query, scope.digest)
        self.assertTrue(same_clue(anchor, self.query))
        changed = replace(self.query, limit=self.query.limit + 1)
        self.assertFalse(same_clue(anchor, changed))
        self.assertFalse(same_clue('', self.query))

    def test_changed_text_breaks_clue_identity(self):
        scope = followup.requisition_scope(self.frame, self.query)
        anchor = anchor_for(self.query, scope.digest)
        different = replace(self.query, text=self.query.text + ' 额外')
        self.assertNotEqual(clue_identity(self.query), clue_identity(different))
        self.assertFalse(same_clue(anchor, different))
