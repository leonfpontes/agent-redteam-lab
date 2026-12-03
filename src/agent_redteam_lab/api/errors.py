"""Every error is ``{"error": code, "message": text}``. No error repeats what the visitor sent: a
validation error names the fields, never their values."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException


class ApiError(Exception):
    def __init__(
        self, status: int, code: str, message: str, headers: Mapping[str, str] | None = None
    ) -> None:
        super().__init__(code)
        self.status, self.code, self.message = status, code, message
        self.headers = dict(headers or {})


def error_response(
    status: int, code: str, message: str, headers: Mapping[str, str] | None = None, **extra: Any
) -> JSONResponse:
    return JSONResponse({"error": code, "message": message, **extra}, status, dict(headers or {}))


_HTTP_CODES = {404: "not_found", 405: "method_not_allowed"}


def invalid_fields(errors: Sequence[Any]) -> list[str]:
    fields: set[str] = set()
    for error in errors:
        kind, loc = error.get("type"), [str(p) for p in error.get("loc", ())]
        if kind == "json_invalid":
            fields.add("body")
        elif kind == "extra_forbidden":
            fields.add("unexpected_field")  # its name came from the visitor
        else:
            fields.add(".".join(loc[1:] if loc[:1] == ["body"] else loc) or "body")
    return sorted(fields)


def install(app: FastAPI) -> None:
    async def api_error(_: Request, exc: Exception) -> JSONResponse:
        assert isinstance(exc, ApiError)  # noqa: S101 - registered for ApiError only
        return error_response(exc.status, exc.code, exc.message, exc.headers)

    async def validation(_: Request, exc: Exception) -> JSONResponse:
        assert isinstance(exc, RequestValidationError)  # noqa: S101
        fields = invalid_fields(exc.errors())
        message = f"Check these fields: {', '.join(fields)}."
        return error_response(422, "invalid_request", message, fields=fields)

    async def http(_: Request, exc: Exception) -> JSONResponse:
        assert isinstance(exc, StarletteHTTPException)  # noqa: S101
        code = _HTTP_CODES.get(exc.status_code, "http_error")
        message = "There is nothing here." if exc.status_code == 404 else "Not allowed here."
        return error_response(exc.status_code, code, message, exc.headers)

    async def unexpected(_: Request, __: Exception) -> JSONResponse:
        return error_response(500, "internal_error", "Something failed on our side.")

    app.add_exception_handler(ApiError, api_error)
    app.add_exception_handler(RequestValidationError, validation)
    app.add_exception_handler(StarletteHTTPException, http)
    app.add_exception_handler(Exception, unexpected)
