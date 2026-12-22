"""Talks to the app. Home Assistant always makes the contact."""

from typing import Any

from aiohttp import ClientError, ClientSession, ClientTimeout

TIMEOUT = ClientTimeout(total=30)


class AppError(Exception):
    """The app could not be reached, or gave an answer that makes no sense."""


class Refused(AppError):
    """The app answered, but does not allow this."""

    def __init__(self, status: int, reason: str) -> None:
        """Keep why, so the user can be told."""
        super().__init__(reason)
        self.status = status
        self.reason = reason


class LinkRevoked(Refused):
    """The connection was ended in the app."""


class App:
    """The budget app, with the secret it gave when it was connected."""

    def __init__(self, session: ClientSession, url: str, secret: str | None = None) -> None:
        """Remember where it is."""
        self._session = session
        self.url = url
        self._secret = secret

    async def connect(self, code: str, link: dict[str, Any]) -> str:
        """Trade the code from the app for a secret."""
        return (await self._ask("POST", "connect", {"code": code, **link}))["secret"]

    async def update_link(self, link: dict[str, Any]) -> None:
        """Tell who may open the panel, and where this Home Assistant is opened."""
        await self._ask("PUT", "link", link)

    async def remove_link(self) -> None:
        """End the connection."""
        await self._ask("DELETE", "link")

    async def open_session(self, user_id: str, is_admin: bool, origin: str) -> dict[str, Any]:
        """Get a short session for the panel."""
        body = {"user_id": user_id, "is_admin": is_admin, "origin": origin}
        return await self._ask("POST", "session", body)

    async def summary(self) -> dict[str, Any]:
        """Get the totals."""
        return await self._ask("GET", "summary")

    async def send_energy(self, days: list[dict[str, Any]]) -> None:
        """Send what was measured per day."""
        await self._ask("PUT", "energy", {"days": days})

    async def _ask(self, method: str, path: str, body: Any = None) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {self._secret}"} if self._secret else {}
        try:
            async with self._session.request(
                method,
                f"{self.url}/api/ha/{path}",
                json=body,
                headers=headers,
                timeout=TIMEOUT,
                allow_redirects=False,
            ) as response:
                try:
                    answer = await response.json()
                except ValueError:
                    answer = None
                status = response.status
        except (ClientError, TimeoutError) as error:
            raise AppError(str(error) or type(error).__name__) from error
        # Only the app itself may end the connection, not a proxy with its own error page.
        reason = answer.get("detail") if isinstance(answer, dict) else None
        if status == 401 and reason == "link_revoked":
            raise LinkRevoked(status, reason)
        if status >= 400 and isinstance(reason, str):
            raise Refused(status, reason)
        if status >= 300 or not isinstance(answer, dict):
            raise AppError(f"unexpected answer with status {status}")
        return answer
