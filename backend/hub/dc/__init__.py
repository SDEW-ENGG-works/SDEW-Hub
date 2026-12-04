"""DC module of the SDEW Hub (page /dc/, routes /api/dc/...): delivery challans made in the hub instead of Tally.

A DC (Tally "Delivery Note") sends material out for job work - bars to machinists, parts to platers / coaters.
The hub keeps the DC, gives it the next number after the last DC in Tally (tally_dc, pulled on DR -> Invoice >
Admin > Pull DC) and prints it in the same layout as Tally's Delivery Note (sample DCs 1598 - 1719, Dec 2026).
"""
from ..http import ApiError, Request, Response, module_route  # noqa: F401

route = module_route("dc")
