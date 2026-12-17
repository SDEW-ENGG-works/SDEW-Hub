"""Stores module of the SDEW Hub (page /stores/, routes /api/stores/...).

The stores person enters every day what came in (part, how many, from which supplier) and what was given out for
production (part, how many, to whom, date and time). Stock in stores follows from that. For an uploaded TAFE
schedule the app makes an Excel: the child parts still required (needed by the BOM less what stores holds) and the
raw material to buy for them. Its own tables (st_*), its own files; nothing else in the hub is read or changed.
"""
from ..http import ApiError, Request, Response, module_route  # noqa: F401

route = module_route("stores")
