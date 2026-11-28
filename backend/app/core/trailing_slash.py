"""Serve "/v1/cases" and "/v1/cases/" alike instead of redirecting between them.

FastAPI/Starlette answer a path that differs from a route only by its trailing slash
with a 307 redirect. The redirect's absolute Location is built from the Host the API
sees, which behind a proxy (the Vite dev server, a load balancer) is a different origin
from the one the browser called — and browsers drop the Authorization header on
cross-origin redirects. The result was a spurious "Not authenticated" 401, after which
the frontend concluded the session had expired and logged the user out.

This middleware rewrites the path to the variant that matches a route, so the request
is served directly with its headers intact.
"""
from __future__ import annotations

from starlette.routing import Match


class TrailingSlashMiddleware:
    def __init__(self, app, router) -> None:
        self.app = app
        self.router = router

    def _path_exists(self, scope) -> bool:
        # PARTIAL means the path matches but the method does not: the path exists, so
        # leave it alone and let the router answer 405 as usual.
        return any(route.matches(scope)[0] != Match.NONE for route in self.router.routes)

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            path = scope.get("path") or "/"
            if path != "/" and not self._path_exists(scope):
                alternative = path[:-1] if path.endswith("/") else path + "/"
                candidate = {**scope, "path": alternative, "raw_path": alternative.encode("utf-8")}
                if self._path_exists(candidate):
                    scope = candidate
        await self.app(scope, receive, send)
