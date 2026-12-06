"""Shared JSON transport for the versioned API."""

import json
from collections.abc import Callable
from typing import NoReturn

from flask import Flask, Response, jsonify, request
from werkzeug.exceptions import HTTPException, RequestEntityTooLarge

from .errors import ApiError, invalid_request

MAX_BODY_BYTES = 262_144

HTTP_ERRORS = {
    400: ("invalid_request", "The request is invalid."),
    404: ("record_not_found", "The requested route does not exist."),
    405: ("method_not_allowed", "The method is unsupported on this route."),
    413: ("request_too_large", f"The HTTP request body must be at most {MAX_BODY_BYTES} bytes."),
    500: ("internal_error", "An unexpected server failure occurred."),
}


def _reject_json_constant(value: str) -> NoReturn:
    raise ValueError(f"{value} is not a JSON number")


def read_json() -> object:
    if request.mimetype != "application/json":
        raise ApiError(415, "unsupported_media_type", "Use Content-Type: application/json.")
    try:
        return json.loads(request.get_data().decode("utf-8"), parse_constant=_reject_json_constant)
    except (ValueError, RecursionError):
        raise invalid_request("The request body must be valid UTF-8 JSON.") from None


def _error_response(error: ApiError) -> Response:
    fields: dict[str, str | int] = {"code": error.code, "message": str(error)}
    if error.current_revision is not None:
        fields["current_revision"] = error.current_revision
    response = jsonify(error=fields)
    response.status_code = error.status
    if error.retry_after is not None:
        response.headers["Retry-After"] = str(error.retry_after)
    return response


def create_api_app(*, authorize: Callable[[], None] | None = None) -> Flask:
    app = Flask(__name__, static_folder=None)
    app.config.update(MAX_CONTENT_LENGTH=MAX_BODY_BYTES, PROVIDE_AUTOMATIC_OPTIONS=False)
    app.url_map.merge_slashes = False

    @app.before_request
    def enforce_api_body_limit() -> None:
        if request.url_rule is None or not request.path.startswith("/api/v1/"):
            return
        if authorize is not None:
            authorize()
        if request.content_length is not None:
            if request.content_length > MAX_BODY_BYTES:
                raise RequestEntityTooLarge()
        elif request.environ.get("wsgi.input_terminated"):
            # Read one extra byte to distinguish a full body from a truncated one.
            request.max_content_length = MAX_BODY_BYTES + 1
            if len(request.get_data()) > MAX_BODY_BYTES:
                raise RequestEntityTooLarge()

    @app.errorhandler(ApiError)
    def handle_api_error(error: ApiError) -> Response:
        return _error_response(error)

    @app.errorhandler(HTTPException)
    def handle_http_error(error: HTTPException) -> Response:
        status = error.code
        if status not in HTTP_ERRORS:
            status = 500
        code, message = HTTP_ERRORS[status]
        response = _error_response(ApiError(status, code, message))
        if status == 405:
            response.headers["Allow"] = error.get_response().headers["Allow"]
        return response

    @app.errorhandler(Exception)
    def handle_unexpected_error(error: Exception) -> Response:
        # Exception details may contain sensitive request or storage data.
        app.logger.error("Unhandled API failure.")
        status = 500
        code, message = HTTP_ERRORS[status]
        return _error_response(ApiError(status, code, message))

    return app
