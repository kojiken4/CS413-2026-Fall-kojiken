"""Serve the studio, its storage API, and the Assign07 RPC endpoint."""

from pathlib import Path

from flask import Flask, Response, send_from_directory

from runtime.assign07.MySolution.lambda_rpc.http import rpc_routes

from .http import create_app as create_storage_app

WEB_ROOT = Path(__file__).with_name("web")


def create_app(*, database_path: Path | None = None, origin: str | None = None) -> Flask:
    app = create_storage_app(database_path=database_path, origin=origin)
    app.register_blueprint(rpc_routes)

    @app.get("/")
    @app.get("/signin")
    @app.get("/register")
    def index() -> Response:
        return send_from_directory(WEB_ROOT, "index.html")

    @app.get("/studio/<path:filename>")
    def studio_asset(filename: str) -> Response:
        return send_from_directory(WEB_ROOT, filename)

    return app
