"""Compatibility shim: the implementation now lives in the Core wheel.

``cyrene_mind.policy.slot_support`` is the packaged source of truth; this module
keeps the accepted eval imports working without a second copy.
"""

from cyrene_mind.policy import slot_support as _impl
from cyrene_mind.policy.slot_support import *  # noqa: F403

_entity_present = _impl._entity_present
_time_role_present = _impl._time_role_present
_value_present = _impl._value_present
