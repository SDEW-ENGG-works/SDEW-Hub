"""Production module of the SDEW Hub (page /production/, routes /api/production/...).

Schedule preparation: TAFE sends 3 to 6 revisions of its schedule a month; SDEW keeps each revision, sees what
changed, and prepares its own month schedule (from a TAFE revision, from another SDEW schedule, or blank), adding
pending parts, its own forecast and other customers' parts. A released SDEW schedule goes to the Stores app, where the
stores manager checks it against the stock; the parts and raw material to procure show back here. Its own tables
(pr_*); the only other app it uses is Stores (linked with Dinesh's approval, 17 Dec 2026).
"""
from ..http import ApiError, Request, Response, module_route  # noqa: F401

route = module_route("production")
