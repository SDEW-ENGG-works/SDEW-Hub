"""Pending DRs module of the SDEW Hub (page /drs/, routes /api/drs/...).

TAFE Channel > Synchron > DR Itemwise Report, the last 90 days, for both plants (MDU = Madurai Operations
K Patti 1000, DBR = Doddaballapur 1030), read by the hub itself (no browser): the report allows 31 days per
search, so 90 days is three searches per plant, each exported as Excel and stored in tafe_drs.

Pending = DR status OPEN, PENDING FOR INVOICE UPDATION or PENDING FOR LR UPDATION (what SDEW still has to
supply / update). Checked on 30-11-2026 against SDEW's own pending list: 379 for DBR (their list: 377).

Refreshed automatically with the other TAFE Channel masters (8 am / 9 pm, Masters page) and with Fetch now.
"""
from ..http import ApiError, Request, Response, module_route  # noqa: F401

route = module_route("drs")
