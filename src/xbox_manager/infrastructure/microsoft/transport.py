"""HTTP transport abstractions and curl-cffi production implementation."""

import asyncio
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, Self, cast, runtime_checkable

from curl_cffi.requests import AsyncSession


class CaseInsensitiveDict(Mapping[str, str]):
    def __init__(self, data: Mapping[str, str] | None = None) -> None:
        self._store: dict[str, tuple[str, str]] = {}
        if data is not None:
            for key, value in data.items():
                self[key] = value

    def __getitem__(self, key: str) -> str:
        return self._store[key.lower()][1]

    def __setitem__(self, key: str, value: str) -> None:
        self._store[key.lower()] = (key, value)

    def __delitem__(self, key: str) -> None:
        del self._store[key.lower()]

    def __iter__(self) -> Iterator[str]:
        return (original_key for original_key, _ in self._store.values())

    def __len__(self) -> int:
        return len(self._store)

    def __contains__(self, key: object) -> bool:
        return isinstance(key, str) and key.lower() in self._store

    def copy(self) -> Self:
        return type(self)(self)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Mapping):
            return False
        other_values = {key.lower(): value for key, value in other.items() if isinstance(key, str)}
        return len(self) == len(other_values) and all(
            other_values.get(key.lower()) == value for key, value in self.items()
        )


@dataclass(slots=True)
class HttpResponseDTO:
    status_code: int
    headers: Mapping[str, str] = field(default_factory=CaseInsensitiveDict)
    text: str = ""
    cookies: dict[str, str] = field(default_factory=dict)
    url: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.headers, CaseInsensitiveDict):
            self.headers = CaseInsensitiveDict(self.headers)

    def get_header(self, key: str, default: str | None = None) -> str | None:
        return self.headers.get(key, default)


@runtime_checkable
class HttpTransportProtocol(Protocol):
    async def request(
        self,
        method: str,
        url: str,
        headers: dict[str, str] | None = None,
        data: dict[str, Any] | str | None = None,
        cookies: dict[str, str] | None = None,
        follow_redirects: bool = False,
        timeout: float = 30.0,
    ) -> HttpResponseDTO: ...

    async def close(self) -> None: ...


DEFAULT_CHROME_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)


class CurlCffiTransport:
    def __init__(
        self,
        impersonate: str = "chrome131",
        default_user_agent: str = DEFAULT_CHROME_USER_AGENT,
    ) -> None:
        self.impersonate = impersonate
        self.default_user_agent = default_user_agent
        self._session: AsyncSession[Any] | None = None
        self._session_loop: asyncio.AbstractEventLoop | None = None

    def _session_for_running_loop(self) -> AsyncSession[Any]:
        loop = asyncio.get_running_loop()
        if self._session is None:
            self._session = AsyncSession(impersonate=self.impersonate)
            self._session_loop = loop
            return self._session
        if self._session_loop is None:
            self._session_loop = loop
            return self._session
        if self._session_loop is not loop or self._session_loop.is_closed():
            self._session = AsyncSession(impersonate=self.impersonate)
            self._session_loop = loop
        return self._session

    async def request(
        self,
        method: str,
        url: str,
        headers: dict[str, str] | None = None,
        data: dict[str, Any] | str | None = None,
        cookies: dict[str, str] | None = None,
        follow_redirects: bool = False,
        timeout: float = 30.0,
    ) -> HttpResponseDTO:
        merged_headers = dict(headers or {})
        if not any(k.lower() == "user-agent" for k in merged_headers):
            merged_headers["User-Agent"] = self.default_user_agent
        response = await self._session_for_running_loop().request(
            cast(
                Literal[
                    "GET", "POST", "PUT", "DELETE", "OPTIONS", "HEAD", "TRACE", "PATCH", "QUERY"
                ],
                method.upper(),
            ),
            url,
            headers=merged_headers,
            data=data,
            cookies=cookies,
            allow_redirects=follow_redirects,
            timeout=timeout,
        )
        return HttpResponseDTO(
            response.status_code,
            dict(response.headers),
            response.text,
            dict(response.cookies.items()),
            str(response.url),
        )

    async def close(self) -> None:
        session = self._session
        self._session = None
        self._session_loop = None
        if session is None:
            return
        try:
            await session.close()
        except RuntimeError:
            return
