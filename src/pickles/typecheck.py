"""Type checking rules.

Types are plain strings: the integer types (``i8`` .. ``u64``), ``str``,
``bool``, ``list``, ``void``, or the name of a class. Every integer type
accepts any integer value; a class type also accepts instances of its
subclasses.
"""

from __future__ import annotations

from .values import INT_SPECS, PKObject


def accepts(declared: str, value: PKObject) -> bool:
    """Can ``value`` be stored somewhere declared as ``declared``?"""
    if declared in INT_SPECS:
        return value.type == "Number"
    return value.is_instance_of(declared)
