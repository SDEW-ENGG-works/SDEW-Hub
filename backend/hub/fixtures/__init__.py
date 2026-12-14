"""Fixtures module of the SDEW Hub (page /fixtures/, routes /api/fixtures/...): TAFE fixture / tooling orders.

Each TAFE fixture PO is followed through 8 steps: PO, advance bill (50 %), advance received, fixture made / trial,
TAFE approval (from TAFE Channel GRIN / payments), MD approval, balance bill (advance adjusted), balance received.
"""
from ..http import ApiError, Request, Response, module_route  # noqa: F401

route = module_route("fixtures")
