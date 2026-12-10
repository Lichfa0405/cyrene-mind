"""Compatibility shim: the implementation now lives in the Core wheel.

``cyrene_mind.policy.temporal_select`` is the packaged source of truth; this
module keeps the accepted eval and diagnostic imports working.
"""

from cyrene_mind.policy import temporal_select as _impl
from cyrene_mind.policy.slot_support import _entity_present
from cyrene_mind.policy.temporal_select import *  # noqa: F403

TOPIC_MIN = _impl.TOPIC_MIN
_TIME_KINDS = _impl._TIME_KINDS
_bigrams = _impl._bigrams
_entity_strength = _impl._entity_strength
_event_time = _impl._event_time
_explicit_date = _impl._explicit_date
_has_place_value = _impl._has_place_value
_has_time_for_role = _impl._has_time_for_role
_has_time_value = _impl._has_time_value
_qualifier_hours = _impl._qualifier_hours
_topic_overlap = _impl._topic_overlap
_value_present = _impl._value_present
