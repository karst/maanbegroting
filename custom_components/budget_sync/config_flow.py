"""Connecting the app, and changing who may open it."""

from collections.abc import Mapping
from typing import Any

import probatio
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_CODE, CONF_URL
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    StatisticSelector,
    StatisticSelectorConfig,
)
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo
from yarl import URL

from .api import App, AppError, Refused
from .const import CONF_SECRET, CONF_USERS, DOMAIN, LOGGER, UTILITIES
from .energy import async_dashboard_meters
from .link import async_administrators, async_link


def _clean_url(text: str) -> str | None:
    """The address without a path. The panel only works over https."""
    text = text.strip()
    try:
        url = URL(text if "://" in text else f"https://{text}")
        if url.scheme != "https" or not url.host:
            return None
        return str(url.origin())
    except ValueError:
        return None


def _settings_schema(names: dict[str, str], values: Mapping[str, Any]) -> probatio.Schema:
    fields: dict[Any, Any] = {
        probatio.Required(
            CONF_USERS, default=[u for u in values.get(CONF_USERS, []) if u in names]
        ): SelectSelector(
            SelectSelectorConfig(
                options=[SelectOptionDict(value=i, label=name) for i, name in names.items()],
                multiple=True,
                mode=SelectSelectorMode.LIST,
            )
        )
    }
    for utility in UTILITIES:
        fields[
            probatio.Optional(utility, description={"suggested_value": values.get(utility, [])})
        ] = StatisticSelector(StatisticSelectorConfig(multiple=True))
    return probatio.Schema(fields)


def _options(user_input: dict[str, Any]) -> dict[str, Any]:
    return {CONF_USERS: user_input[CONF_USERS]} | {
        utility: user_input.get(utility, []) for utility in UTILITIES
    }


class BudgetConfigFlow(ConfigFlow, domain=DOMAIN):
    """Connect with a code from the app."""

    VERSION = 1

    def __init__(self) -> None:
        """Start without anything filled in."""
        self._url = ""
        self._code = ""

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> BudgetOptionsFlow:
        """Change who has access, and the meters."""
        return BudgetOptionsFlow()

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for the address of the app and the code it shows."""
        errors: dict[str, str] = {}
        if user_input is not None:
            url = _clean_url(user_input[CONF_URL])
            if url is None:
                errors[CONF_URL] = "invalid_url"
            else:
                # The code works once, so it is only used when everything is filled in.
                self._url, self._code = url, user_input[CONF_CODE]
                return await self.async_step_access()
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                probatio.Schema(
                    {
                        probatio.Required(CONF_URL): str,
                        probatio.Required(CONF_CODE): str,
                    }
                ),
                user_input or {CONF_URL: self._url},
            ),
            errors=errors,
        )

    async def async_step_zeroconf(self, discovery_info: ZeroconfServiceInfo) -> ConfigFlowResult:
        """The app announced itself on the home network."""
        url = _clean_url(discovery_info.properties.get("url") or "")
        if url is None:
            return self.async_abort(reason="invalid_discovery")
        await self.async_set_unique_id(url)
        self._abort_if_unique_id_configured()
        self._url = url
        self.context["title_placeholders"] = {"name": URL(url).host or url}
        return await self.async_step_discovered()

    async def async_step_discovered(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Only the code is left. The address is shown, as anyone could announce one."""
        if user_input is not None:
            self._code = user_input[CONF_CODE]
            return await self.async_step_access()
        return self._ask_code()

    def _ask_code(self, errors: dict[str, str] | None = None) -> ConfigFlowResult:
        return self.async_show_form(
            step_id="discovered",
            data_schema=probatio.Schema({probatio.Required(CONF_CODE): str}),
            description_placeholders={"url": self._url},
            errors=errors or {},
        )

    async def async_step_access(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Pick who may open the panel, and check the meters that were found."""
        names = await async_administrators(self.hass)
        if user_input is None:
            values = {CONF_USERS: list(names)[:1], **await async_dashboard_meters(self.hass)}
        else:
            values = _options(user_input)
        errors: dict[str, str] = {}
        if user_input is not None:
            if not user_input[CONF_USERS]:
                errors[CONF_USERS] = "nobody"
            else:
                secret, error = await self._connect(self._url, self._code, values)
                if secret:
                    await self.async_set_unique_id(self._url, raise_on_progress=False)
                    return self.async_create_entry(
                        title="Maanbegroting",
                        data={CONF_URL: self._url, CONF_SECRET: secret},
                        options=values,
                    )
                if error == "wrong_code":
                    return self._ask_code({CONF_CODE: error})
                errors["base"] = error
        return self.async_show_form(
            step_id="access",
            data_schema=_settings_schema(names, values),
            errors=errors,
        )

    async def _connect(
        self, url: str, code: str, options: Mapping[str, Any]
    ) -> tuple[str | None, str]:
        app = App(async_get_clientsession(self.hass), url)
        try:
            return await app.connect(code, await async_link(self.hass, options)), ""
        except Refused as error:
            return None, "wrong_code" if error.reason == "wrong_code" else "cannot_connect"
        except AppError as error:
            LOGGER.warning("Could not connect to %s: %s", url, error)
            return None, "cannot_connect"

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        """The connection was ended in the app."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for a new code; everything else stays as it was."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            url = entry.data[CONF_URL]
            secret, error = await self._connect(url, user_input[CONF_CODE], entry.options)
            if secret:
                return self.async_update_reload_and_abort(entry, data_updates={CONF_SECRET: secret})
            errors[CONF_CODE if error == "wrong_code" else "base"] = error
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=probatio.Schema({probatio.Required(CONF_CODE): str}),
            errors=errors,
        )


class BudgetOptionsFlow(OptionsFlowWithReload):
    """Change who has access, and the meters."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show and save the settings."""
        errors: dict[str, str] = {}
        values: Mapping[str, Any] = self.config_entry.options
        if user_input is not None:
            values = _options(user_input)
            if values[CONF_USERS]:
                return self.async_create_entry(data=dict(values))
            errors[CONF_USERS] = "nobody"
        return self.async_show_form(
            step_id="init",
            data_schema=_settings_schema(await async_administrators(self.hass), values),
            errors=errors,
        )
