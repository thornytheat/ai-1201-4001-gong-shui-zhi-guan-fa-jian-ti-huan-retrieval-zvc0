from pathlib import Path
import json
import time

from .domain import DepotOperator, InputError, RevisionConflict, fingerprint, integer, object_value, rows, wording
from .ledger import MaintenanceLedger
from .plate_alias import service as intake
from .water_catalog import service as sources
from .valve_terms import service as recall
from .coupling_gate import service as gate
from .pressure_order import service as order
from .depot_issue import service as dispatch
from .shift_followup import service as followup


class ValveDesk:
    def __init__(self, storage, clock=None):
        self.store = MaintenanceLedger(storage)
        self.clock = clock or (lambda: int(time.time()))

    def publish(self, envelope):
        submitted = object_value(envelope, 'publication')
        at = integer(submitted.get('effective', self.clock()), 'effective')
        expected = integer(submitted.get('expected_cursor'), 'expected_cursor')
        changes = object_value(submitted.get('patch'), 'patch')
        frame = self.store.publish(expected,at, lambda state: sources.assemble(state,changes,at))
        return {'cursor':frame.catalog_revision.cursor,'generation':frame.catalog_revision.generation, 'digest':frame.catalog_revision.digest,
                'quarantined':sources.quarantine_summary(frame)}

    def seed(self, fixture):
        if not self.store.status()['cursor']:
            initial = {'expected_cursor':0,'effective':fixture['effective'],'patch':fixture['initial']}
            try:
                self.publish(initial)
            except RevisionConflict:
                if not self.store.status()['cursor']:
                    raise
        return self.store.status()

    def rollback(self, envelope):
        request = object_value(envelope, 'rollback')
        frame = self.store.rollback(request.get('expected_cursor'),request.get('effective',self.clock()),
                                    request.get('generation'))
        return {'cursor':frame.catalog_revision.cursor,'digest':frame.catalog_revision.digest,'generation':frame.catalog_revision.generation}

    def _read(self, raw, actor):
        envelope = object_value(raw, 'request')
        now = self.clock()
        at = integer(envelope.get('at', now), 'as-of time')
        if not actor.operator and at != now:
            raise InputError('only operators can replay a historical or future view')
        frame, head = self.store.frame(at)
        visibility = fingerprint((actor.key, sorted(actor.roles), actor.operator))
        session = wording(envelope.get('session', ''),'session',80)
        turn = integer(envelope.get('turn',0),'turn')
        anchor = ''
        if session and turn:
            anchor = self.store.contextual_hint(actor.key,session,turn,head,visibility)
        query = intake.preflight(envelope,actor,frame,now,anchor)
        entry = sources.resolve(frame,query)
        admitted, denials = gate.filter_records(query,entry,frame)
        offers = recall.retrieve(query,entry,admitted,frame)
        scope = followup.requisition_scope(frame, query)
        return query, frame, entry, admitted, denials, offers, visibility, anchor, scope, head

    def decide(self, raw, actor):
        query, frame, entry, admitted, denials, offers, visibility, anchor, scope, head = self._read(raw, actor)
        clue = followup.clue_key(query)
        continuity = self._release_continuity(query, frame, scope, head, anchor)
        # Same-shift retry with an unchanged clue reuses the existing receipt.
        # A new clue (or a non-session request) always opens a fresh receipt.
        if query.session and anchor and followup.repeats_clue(anchor, query):
            carried_scope = followup.carried_scope(anchor)
            carried = self.store.prior_thread_receipt(actor.key, query.session, clue, query.turn)
            # A same-clue retry only reuses the receipt when the requisition's
            # catalog inputs are unchanged. A re-edition that touches this
            # requisition forces a fresh decision even though the clue is the
            # same, so a withdrawn valve can never be re-issued from an old slip.
            if carried is not None and carried.get('scope_digest') == scope.digest and carried_scope == scope.digest:
                # The stored receipt stays byte-identical (no new receipt), but
                # the thread still advances to this turn and the caller learns
                # whether the current release affects this requisition.
                turn_anchor = followup.scope_anchor(frame, query)
                self.store.touch_thread(actor.key, query.session, query.turn,
                                        visibility, turn_anchor, frame.catalog_revision.cursor)
                reused = dict(carried)
                reused['release_continuity'] = continuity
                return reused
        choice = order.rank(query,offers,entry,frame)
        overview = recall.compare_recall(query,offers)
        overview['index_digest'] = recall.index_identity(entry,admitted)
        payload, next_anchor = dispatch.finalize(query,choice,entry,frame,overview,denials)
        request_id = dispatch.receipt_identity(raw,query,entry.catalog_revision)
        payload['release_continuity'] = continuity
        payload['scope_digest'] = scope.digest
        payload['clue_digest'] = clue
        turn_anchor = followup.scope_anchor(frame, query)
        receipt = dispatch.seal_receipt(payload,request_id)
        next_turn = (query.session,query.turn,visibility,turn_anchor) if query.session else None
        thread = (query.session, clue, query.turn) if query.session else None
        return self.store.record(actor.key,request_id,entry.catalog_revision,receipt,next_turn,thread)

    def _release_continuity(self, query, frame, scope, head, anchor):
        """Compare the current release against the scope the thread last saw.

        Replay requests have no conversation anchor: they simply report the
        current scope without comparing, so history can never rewrite the
        shift's follow-up record.
        """
        report = {'cursor': frame.catalog_revision.cursor,
                  'generation': frame.catalog_revision.generation,
                  'scope_digest': scope.digest,
                  'continuity': 'current-release',
                  'affected_areas': []}
        if not anchor:
            return report
        carried = followup.carried_scope(anchor)
        if not carried:
            return report
        previous_cursor = self.store.thread_cursor(query.actor.key, query.session)
        if carried == scope.digest:
            # Same requisition inputs, even if a new cursor was published:
            # the half-finished lookup can carry on.
            report['continuity'] = 'scope-unaffected'
            if previous_cursor is not None:
                report['previous_cursor'] = previous_cursor
            return report
        # The scope changed. Locate the frame the anchor was built on to name
        # the affected areas, falling back to a generic marker.
        if previous_cursor is not None and previous_cursor != frame.catalog_revision.cursor:
            prior_frame, _ = self.store.frame_at_cursor(previous_cursor)
            verdict = followup.assess_impact(prior_frame, frame, query)
            report.update(verdict.as_report())
        else:
            report['previous_cursor'] = previous_cursor
            report['previous_scope_digest'] = carried
            report['continuity'] = 'recheck-required'
            report['affected_areas'] = ['scope-changed']
        return report

    def batch(self, body, actor):
        submitted = rows(body, 'queries', 30)
        if any(not isinstance(row, dict) or row.get('session') for row in submitted):
            raise InputError('batch requires independent query objects')
        # Pin the server clock once for the batch. Every row still computes its own
        # candidate features, permission set and term contributions.
        point = self.clock()
        fixed = ValveDesk.__new__(ValveDesk)
        fixed.store = self.store
        fixed.clock = lambda: point
        replies = [fixed.decide(request, actor) for request in submitted]
        return {'results':replies,'reconciliation':dispatch.replay_summary(replies)}

    def diagnostics(self, raw, actor):
        if not actor.operator:
            raise InputError('diagnostics require operator role')
        query, frame, state, allowed, denials, offers, _scope_info = self._read(raw,actor)[:7]
        assigned = order.rank(query,offers,state,frame)
        gate_info = gate.inspect_gate(query,state,frame)
        gate_info['active_withdrawals'] = gate.hold_overview(frame,query.at)
        gate_info['totals'] = gate.exclusion_counts(state,allowed,denials)
        scope = followup.requisition_scope(frame, query)
        return {'intake':intake.inspect(raw,actor,frame,query.at),'source':sources.inventory(frame,query),
                'gate':gate_info,'recall':recall.diagnose(query,state,allowed,frame),
                'ranking':order.explain_order(offers,assigned,query.limit),
                'requisition_scope':scope.digest,
                'released_cursor':frame.catalog_revision.cursor}


def fixture_at(source):
    data = json.loads(Path(source).read_text(encoding='utf-8'))
    return object_value(data, 'demonstration data')


def sample_actor(data):
    return DepotOperator(data['actor'],frozenset(data['roles']),True)
