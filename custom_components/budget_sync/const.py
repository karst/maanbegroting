"""Names shared by the parts of the integration."""

import logging
from datetime import timedelta

DOMAIN = "budget_sync"
LOGGER = logging.getLogger(__package__)

CONF_SECRET = "secret"
CONF_USERS = "users"
# Statistics per utility, as the app calls them.
UTILITIES = ("electricity", "solar_export", "gas", "water")

PANEL_URL = "maanbegroting"
PANEL_ELEMENT = "maanbegroting-panel"
STATIC_URL = f"/{DOMAIN}_static"

UPDATE_EVERY = timedelta(minutes=15)
SEND_ENERGY_EVERY = timedelta(hours=6)
# The first time all of the last two years, later only what can still change.
HISTORY_DAYS = 730
RECENT_DAYS = 10
