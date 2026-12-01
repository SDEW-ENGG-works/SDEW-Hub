"""Pending DRs module of the SDEW Hub (page /drs/, routes /api/drs/...).

TAFE Channel > Synchron > DR Itemwise Report, the last 90 days, for both plants (MDU = Madurai Operations
K Patti 1000, DBR = Doddaballapur 1030), read by the hub itself (no browser): the report allows 31 days per
search, so 90 days is three searches per plant, each exported as Excel and stored in tafe_drs.

Pending = DR status OPEN or PENDING FOR INVOICE UPDATION. PENDING FOR LR UPDATION (invoiced, only the LR not
updated) is not pending: checked on 01-12-2026 against SDEW's own pending lists, MDU 455 and DBR 395 DRs, every
DR, part, quantity and date the same.

Refreshed automatically with the other TAFE Channel masters (8 am / 9 pm, Masters page) and with Fetch now.
"""
from ..http import ApiError, Request, Response, module_route  # noqa: F401

route = module_route("drs")
