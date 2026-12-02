from ..domain import canonical, fresh, read_records, is_visible
from .contracts import (
    ImpactVerdict,
    RequisitionScope,
    anchor_for,
    anchor_scope_digest,
    clue_identity,
    same_clue,
)


def _stable(value):
    """JSON-stable nested structure suitable for fingerprinting."""
    return canonical(value)


def _active_aliases(frame, query):
    rows = frame.data.get('rules', [])
    region = query.repair_specs.get('zone', '')
    kept = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        begin = row.get('begin', 0)
        until = row.get('until', 2**52)
        if begin <= query.at < until and (not row.get('zone') or row.get('zone') == region):
            kept.append((row.get('from', ''), row.get('to', ''), row.get('zone', ''),
                         row.get('priority', 0), begin, until))
    return tuple(sorted(kept))


def _active_restrictions(frame, query):
    kept = []
    for row in frame.data.get('holds', []):
        if not isinstance(row, dict):
            continue
        begin = row.get('begin', 0)
        until = row.get('until', 0)
        if begin <= query.at < until:
            kept.append((row.get('id', ''), tuple(sorted(row.get('zones', []))),
                         begin, until, row.get('reason', '')))
    return tuple(sorted(kept))


def _scoped_cards(frame, query):
    records, _ = read_records(frame.data.get('records', []))
    return tuple(sorted(
        (rec.key, rec.begin, rec.until, rec.updated, rec.label, rec.group,
         _stable(rec.fitting_specs), rec.tags, tuple(sorted(rec.roles)))
        for rec in fresh(records, query.at) if is_visible(rec, query.actor)
    ))


def _scoped_config(frame):
    config = frame.data.get('config', {})
    if not isinstance(config, dict):
        config = {}
    # Only the sections the decision chain actually consults.
    sections = {key: config.get(key, {}) for key in ('retrieval', 'ranking', 'query_budget')}
    return tuple(sorted((key, _stable(value)) for key, value in sections.items()))


def _scoped_signals(frame):
    kept = []
    for key in ('signals', 'campaigns', 'exposures'):
        for row in frame.data.get(key, []):
            if isinstance(row, dict):
                kept.append((key, _stable(row)))
    return tuple(sorted(kept))


def requisition_scope(frame, query):
    """Build the query-scoped view of a release for impact comparison."""
    return RequisitionScope(
        release_cursor=frame.catalog_revision.cursor,
        release_generation=frame.catalog_revision.generation,
        terms=tuple(query.plate_terms),
        region=query.repair_specs.get('zone', ''),
        visible_cards=_scoped_cards(frame, query),
        alias_rows=_active_aliases(frame, query),
        restriction_rows=_active_restrictions(frame, query),
        config_block=_scoped_config(frame),
        signal_rows=_scoped_signals(frame),
    )


def _diff_areas(previous, current):
    areas = []
    if previous.visible_cards != current.visible_cards:
        areas.append('catalog-records')
    if previous.alias_rows != current.alias_rows:
        areas.append('alias-rules')
    if previous.restriction_rows != current.restriction_rows:
        areas.append('restrictions')
    if previous.config_block != current.config_block:
        areas.append('configuration')
    if previous.signal_rows != current.signal_rows:
        areas.append('ranking-signals')
    if previous.terms != current.terms:
        areas.append('rewritten-terms')
    return tuple(areas)


def assess_impact(previous_frame, current_frame, query):
    """Decide whether moving between releases changes this requisition.

    The decision is based solely on what the requisition reads, not on the
    cursor alone. A release touching an unrelated part leaves the scope intact.
    """
    previous = requisition_scope(previous_frame, query)
    current = requisition_scope(current_frame, query)
    return ImpactVerdict(
        previous.release_cursor, current.release_cursor,
        previous.digest, current.digest, _diff_areas(previous, current),
    )


def scope_anchor(frame, query):
    return anchor_for(query, requisition_scope(frame, query).digest)


def clue_key(query):
    return clue_identity(query)


def carried_scope(anchor):
    """Scope digest carried by a turn anchor (empty string when none)."""
    return anchor_scope_digest(anchor)


def repeats_clue(anchor, query):
    return same_clue(anchor, query)
