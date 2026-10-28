from collections import deque
from typing import Any

from xbox_manager.infrastructure.microsoft.transport import (
    CaseInsensitiveDict,
    HttpResponseDTO,
)


class MockHttpTransport:
    def __init__(self, responses: list[HttpResponseDTO] | None = None) -> None:
        self.responses = deque(responses or [])
        self.requests: list[dict[str, Any]] = []
        self.closed: bool = False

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
        self.requests.append(
            {
                "method": method,
                "url": url,
                "headers": headers or {},
                "data": data,
                "cookies": cookies or {},
                "follow_redirects": follow_redirects,
                "timeout": timeout,
            }
        )
        if not self.responses:
            raise RuntimeError("Mock HTTP transport has no queued response.")
        response = self.responses.popleft()
        response.headers = CaseInsensitiveDict(
            {key.lower(): value for key, value in response.headers.items()}
        )
        return response

    async def close(self) -> None:
        self.closed = True
