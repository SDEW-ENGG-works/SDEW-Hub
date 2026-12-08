"""Shirdi Sai module of the SDEW Hub (page /ssew/, routes /api/ssew/...): Shirdi Sai Engineering Works' DCs to
Sri Durga Engineering Works and the tax invoice for them every 10 days (1-10, 11-20, 21-end of month)."""
from ..http import ApiError, Request, Response, module_route  # noqa: F401

route = module_route("ssew")
