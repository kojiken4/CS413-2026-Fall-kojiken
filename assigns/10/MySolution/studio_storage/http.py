"""Flask transport for the v1 storage API."""

from os import environ
from pathlib import Path

from flask import Blueprint, Flask, Response, g, jsonify, request

from .api_http import create_api_app, read_json as _read_json
from .auth import Authentication
from .auth_http import AuthHTTP
from .models import Collection, Program
from .service import revision_tag
from .sqlite_store import SQLiteDatabase
from .validation import case_write, collection_write, page_parameters, program_write, record_id


def _record_response(key: str, record: Program | Collection, status: int = 200) -> Response:
    response = jsonify({key: record.to_dict()})
    response.status_code = status
    response.headers["ETag"] = revision_tag(record.revision)
    return response


def create_app(*, database_path: Path | None = None, origin: str | None = None) -> Flask:
    library = Blueprint("library", __name__, url_prefix="/api/v1")

    def require_library_account() -> None:
        if request.blueprint == library.name:
            account_id = auth.require_account(mutation=request.method not in {"GET", "HEAD", "OPTIONS"})
            g.library = database.library(account_id)

    app = create_api_app(authorize=require_library_account)
    if database_path is None:
        database_path = Path(environ.get("LAMBDA_STUDIO_DB", Path(app.instance_path) / "studio.sqlite3"))
    if origin is None:
        origin = environ.get("LAMBDA_STUDIO_ORIGIN", "http://127.0.0.1:8001")
    database_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    database = SQLiteDatabase(database_path)
    auth = AuthHTTP(Authentication(database), origin)
    app.register_blueprint(auth.routes)

    @library.after_request
    def prevent_library_caching(response: Response) -> Response:
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/api/v1/health")
    def health() -> Response:
        return jsonify(status="ok", version="1.0")

    @library.post("/programs")
    def create_program() -> Response:
        program = g.library.create_program(program_write(_read_json()))
        return _record_response("program", program, status=201)

    @library.get("/programs")
    def list_programs() -> Response:
        limit, cursor = page_parameters(request.args.to_dict(flat=False))
        items, next_cursor = g.library.list_programs(limit, cursor)
        return jsonify(items=[program.to_dict() for program in items], next_cursor=next_cursor)

    @library.get("/programs/<program_id>")
    def get_program(program_id: str) -> Response:
        return _record_response("program", g.library.get_program(record_id(program_id)))

    @library.put("/programs/<program_id>")
    def update_program(program_id: str) -> Response:
        program_id = record_id(program_id)
        if_match = request.headers.get("If-Match")
        # Check preconditions before parsing the payload. The write checks again
        # inside the write transaction in case another caller won.
        g.library.check_program_revision(program_id, if_match)
        program = g.library.update_program(program_id, if_match, program_write(_read_json()))
        return _record_response("program", program)

    @library.delete("/programs/<program_id>")
    def delete_program(program_id: str) -> Response:
        g.library.delete_program(record_id(program_id), request.headers.get("If-Match"))
        return Response(status=204)

    @library.post("/collections")
    def create_collection() -> Response:
        collection = g.library.create_collection(collection_write(_read_json()))
        return _record_response("collection", collection, status=201)

    @library.get("/collections")
    def list_collections() -> Response:
        limit, cursor = page_parameters(request.args.to_dict(flat=False))
        items, next_cursor = g.library.list_collections(limit, cursor)
        return jsonify(items=[collection.to_dict() for collection in items], next_cursor=next_cursor)

    @library.get("/collections/<collection_id>")
    def get_collection(collection_id: str) -> Response:
        return _record_response("collection", g.library.get_collection(record_id(collection_id)))

    @library.put("/collections/<collection_id>")
    def update_collection(collection_id: str) -> Response:
        collection_id = record_id(collection_id)
        if_match = request.headers.get("If-Match")
        g.library.check_collection_revision(collection_id, if_match)
        collection = g.library.update_collection(collection_id, if_match, collection_write(_read_json()))
        return _record_response("collection", collection)

    @library.delete("/collections/<collection_id>")
    def delete_collection(collection_id: str) -> Response:
        g.library.delete_collection(record_id(collection_id), request.headers.get("If-Match"))
        return Response(status=204)

    @library.post("/collections/<collection_id>/cases")
    def append_case(collection_id: str) -> Response:
        collection_id = record_id(collection_id)
        if_match = request.headers.get("If-Match")
        g.library.check_collection_revision(collection_id, if_match)
        collection = g.library.append_case(collection_id, if_match, case_write(_read_json()))
        return _record_response("collection", collection, status=201)

    @library.put("/collections/<collection_id>/cases/<case_id>")
    def update_case(collection_id: str, case_id: str) -> Response:
        collection_id = record_id(collection_id)
        case_id = record_id(case_id)
        if_match = request.headers.get("If-Match")
        g.library.check_case_revision(collection_id, case_id, if_match)
        collection = g.library.update_case(collection_id, case_id, if_match, case_write(_read_json()))
        return _record_response("collection", collection)

    @library.delete("/collections/<collection_id>/cases/<case_id>")
    def delete_case(collection_id: str, case_id: str) -> Response:
        collection = g.library.delete_case(
            record_id(collection_id), record_id(case_id), request.headers.get("If-Match"),
        )
        return _record_response("collection", collection)

    app.register_blueprint(library)
    return app
