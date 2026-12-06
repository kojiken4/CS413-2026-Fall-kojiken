"""Flask transport for the JSON-RPC endpoint."""

import json
from typing import NoReturn

from flask import Blueprint, Flask, Response, jsonify, request
from werkzeug.exceptions import RequestEntityTooLarge

from . import service
from .dispatcher import RpcError, dispatch, error_response


MAX_BODY_BYTES = 262_144
MAX_BATCH_CALLS = 8
rpc_routes = Blueprint("lambda_rpc", __name__)


def health(params: dict) -> dict:
    if params:
        raise RpcError(-32602, "Invalid params")
    return {"status": "ok", "version": "1.0"}


def _reject_non_json_number(token: str) -> NoReturn:
    raise ValueError(f"{token} is not a JSON number")


METHODS = {
    "service.health": health,
    "lambda.typecheck": service.typecheck,
    "lambda.interpret": service.interpret,
    "lambda.compile": service.compile_source,
}


@rpc_routes.post("/rpc", provide_automatic_options=False)
def rpc() -> Response:
    if request.content_length is not None and request.content_length > MAX_BODY_BYTES:
        return Response(status=413)
    if request.mimetype != "application/json":
        return Response(status=415)

    # Read one extra byte to detect oversized requests without Content-Length.
    request.max_content_length = MAX_BODY_BYTES + 1
    try:
        body = request.get_data()
    except RequestEntityTooLarge:
        return Response(status=413)
    if len(body) > MAX_BODY_BYTES:
        return Response(status=413)
    try:
        payload = json.loads(body.decode("utf-8"), parse_constant=_reject_non_json_number)
    except (ValueError, RecursionError):
        return jsonify(error_response(None, RpcError(-32700, "Parse error")))

    if isinstance(payload, list) and len(payload) > MAX_BATCH_CALLS:
        return jsonify(error_response(None, RpcError(-32600, "Invalid Request")))
    reply = dispatch(payload, METHODS)
    if reply is None:
        return Response(status=204)
    return jsonify(reply)


def create_app() -> Flask:
    app = Flask(__name__, static_folder=None)
    app.register_blueprint(rpc_routes)
    return app
