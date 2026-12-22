"""Who may open the panel, and at which addresses this Home Assistant is opened."""

from collections.abc import Mapping
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.network import NoURLAvailableError, get_url

from .const import CONF_USERS


async def async_administrators(hass: HomeAssistant) -> dict[str, str]:
    """Everyone who could be picked, the owner first."""
    users = [
        user
        for user in await hass.auth.async_get_users()
        if user.is_active and user.is_admin and not user.system_generated
    ]
    users.sort(key=lambda user: (not user.is_owner, user.name or ""))
    return {user.id: user.name or user.id for user in users}


def _addresses(hass: HomeAssistant) -> list[str]:
    found = []
    for wanted in (
        {"allow_internal": False, "allow_cloud": False},
        {"allow_external": False},
        {"require_cloud": True},
    ):
        try:
            found.append(get_url(hass, allow_ip=True, **wanted))
        except NoURLAvailableError:
            continue
    return list(dict.fromkeys(found))


async def async_link(hass: HomeAssistant, options: Mapping[str, Any]) -> dict[str, Any]:
    """What the app needs to know. Someone who is no administrator anymore is left out."""
    names = await async_administrators(hass)
    picked = [user for user in options.get(CONF_USERS, []) if user in names]
    return {
        "origins": _addresses(hass),
        "users": [{"id": user, "name": names[user]} for user in picked],
    }
