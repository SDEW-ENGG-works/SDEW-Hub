"""Importing this package registers every API route of the hub and of its three modules.

  /api/login, /api/logout, /api/auth     shared login
  /api/hub/...                           Today, search, invoice trail, part / PO / DR pages, drop box
  /api/supp/...                          Supplementary Bill (old app's /api/... routes)
  /api/chep/...                          CHEP Transfer
  /api/dqms/...                          DQMS Upload
  /api/grin/...                          GRIN & Payments
  /api/pay/...                           Payments (payment marking + sales GRN marking)
  /api/masters/...                       Masters: TAFE Channel sync (8 am / 9 pm), PO master
  /api/drinv/...                         DR -> Invoice: drafts from Delivery Requests, sent to Tally
  /api/drs/...                           Pending DRs: TAFE Channel DR Itemwise Report, last 90 days
  /api/dc/...                            DC: delivery challans made in the hub (instead of Tally)
  /api/fixtures/...                      Fixtures: TAFE fixture POs, advance / MD approval / balance
  /api/ssew/...                          Shirdi Sai: its DCs to SDEW and the invoice every 10 days
"""
from . import admin, hub, login, masters  # noqa: F401
from ..supp import handlers as _supp  # noqa: F401
from ..chep import handlers as _chep  # noqa: F401
from ..dqms import handlers as _dqms  # noqa: F401
from ..grin import handlers as _grin  # noqa: F401
from ..pay import handlers as _pay  # noqa: F401
from ..pocheck import handlers as _pocheck  # noqa: F401
from ..drinv import handlers as _drinv  # noqa: F401
from ..drs import handlers as _drs  # noqa: F401
from ..dc import handlers as _dc  # noqa: F401
from ..ssew import handlers as _ssew  # noqa: F401
from ..fixtures import handlers as _fixtures  # noqa: F401
from ..stores import handlers as _stores  # noqa: F401  (Stores app, added 16 Dec 2026)
from ..production import handlers as _production  # noqa: F401  (Production app, added 17 Dec 2026)
