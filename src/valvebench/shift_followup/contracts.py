from dataclasses import dataclass, field

from ..domain import fingerprint


@dataclass(frozen=True)
class RequisitionScope:
    """Everything that can move a requisition's decision inside one release.

    The fingerprint deliberately covers only what the requisition actually reads:
    the aliases rewriting its terms, the records visible to the actor that are
    live at the query time, and the restrictions/config/ranking signals applied
    to those records. A release that changes unrelated cards does not change
    this fingerprint, so already-checked work can continue.
    """

    release_cursor: int
    release_generation: int
    terms: tuple[str, ...]
    region: str
    visible_cards: tuple[tuple, ...]
    alias_rows: tuple[tuple, ...]
    restriction_rows: tuple[tuple, ...]
    config_block: tuple[tuple, ...]
    signal_rows: tuple[tuple, ...]

    @property
    def digest(self):
        return fingerprint({
            'terms': self.terms,
            'region': self.region,
            'visible_cards': self.visible_cards,
            'alias_rows': self.alias_rows,
            'restriction_rows': self.restriction_rows,
            'config_block': self.config_block,
            'signal_rows': self.signal_rows,
        })


@dataclass(frozen=True)
class ImpactVerdict:
    """Whether a newer release changes anything this requisition depends on."""

    previous_cursor: int
    current_cursor: int
    previous_digest: str
    current_digest: str
    affected_areas: tuple[str, ...] = field(default_factory=tuple)

    @property
    def affected(self):
        return bool(self.affected_areas)

    @property
    def continuity(self):
        # A new cursor whose requisition-scoped inputs are untouched lets the
        # half-finished lookup carry on; anything else forces a fresh lookup.
        return 'recheck-required' if self.affected else 'scope-unaffected'

    def as_report(self):
        return {
            'previous_cursor': self.previous_cursor,
            'current_cursor': self.current_cursor,
            'previous_scope_digest': self.previous_digest,
            'current_scope_digest': self.current_digest,
            'continuity': self.continuity,
            'affected_areas': list(self.affected_areas),
        }


def clue_identity(query):
    """Stable identity of the requisition clue carried across turns.

    Same text, same operating context and same limit means the repair crew
    retried the same clue; any change opens a new receipt.
    """
    return fingerprint({
        'text': query.text,
        'context': query.repair_specs,
        'limit': query.limit,
    })


def anchor_for(query, scope_digest):
    """Turn anchor binding the clue to the requisition scope it was checked on.

    Kept reversible (prefix + digests) so a later turn can tell whether the
    incoming request repeats the same clue without any extra lookup.
    """
    return f'clue:{clue_identity(query)}.scope:{scope_digest}'


def anchor_clue(anchor):
    if not anchor or not anchor.startswith('clue:'):
        return ''
    head, _, _ = anchor.partition('.scope:')
    return head[len('clue:'):]


def anchor_scope_digest(anchor):
    marker = '.scope:'
    if not anchor or marker not in anchor:
        return ''
    return anchor.split(marker, 1)[1]


def same_clue(anchor, query):
    """True when the incoming turn repeats the clue the anchor was built for."""
    return bool(anchor) and anchor_clue(anchor) == clue_identity(query)
