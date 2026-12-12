"""HTTP transport shared by legacy and Manipulation Bridge endpoints."""
from dataclasses import dataclass
from collections.abc import Callable
import httpx
from fastapi import HTTPException


@dataclass(frozen=True)
class ConsoleResponse:
    status_code: int
    content_type: str
    body: bytes

    def as_httpx(self) -> httpx.Response:
        return httpx.Response(self.status_code, content=self.body, headers={'Content-Type': self.content_type})


class ConsoleTransport:
    def __init__(self, client_factory: Callable[[], httpx.AsyncClient]):
        self.client_factory = client_factory

    async def request(self, method: str, path: str, *, target: str | None = None,
                      json_body=None, raw_body: bytes | None = None,
                      content_type: str | None = None, timeout_s: float = 10.0) -> ConsoleResponse:
        headers = {'Accept': 'application/json'}
        if target is not None:
            if target not in ('physical', 'isaac'):
                raise HTTPException(422, 'Unknown execution target')
            headers['X-AX4LAB-Target'] = target
        command = method not in ('GET', 'HEAD')
        async with self.client_factory() as client:
            if command:
                try:
                    session = await client.get('/api/session', timeout=10.0)
                    session.raise_for_status()
                    session_data = session.json()
                    token = session_data.get('token') if isinstance(session_data, dict) else None
                except (httpx.HTTPError, ValueError) as exc:
                    raise HTTPException(503, 'B601 task console unavailable') from exc
                if not isinstance(token, str) or not token.strip():
                    raise HTTPException(502, 'Invalid B601 task console session')
                headers['X-Rebot-Token'] = token
            if content_type:
                headers['Content-Type'] = content_type
            kwargs = {'content': raw_body} if raw_body is not None else {'json': json_body} if command else {}
            try:
                response = await client.request(method, '/api' + path, headers=headers,
                                                timeout=httpx.Timeout(timeout_s, connect=2.0), **kwargs)
            except httpx.HTTPError as exc:
                message = ('B601 command outcome unavailable. Check run status before retrying.'
                           if command else 'B601 task console unavailable')
                raise HTTPException(504 if command else 503, message) from exc
        return ConsoleResponse(response.status_code, response.headers.get('content-type', 'application/json'), response.content)
