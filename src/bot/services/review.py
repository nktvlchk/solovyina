"""How a card of the personal deck is asked. Kept in the `ask` column."""

from __future__ import annotations

ASK_FIX = "fix"  # front: the mistake, back: the correction
ASK_SAY = "say"  # front: Russian, back: Ukrainian
ASK_MEAN = "mean"  # front: Ukrainian, back: its translation or definition
ASKS = frozenset({ASK_FIX, ASK_SAY, ASK_MEAN})
