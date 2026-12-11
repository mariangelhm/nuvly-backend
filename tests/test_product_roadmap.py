from copy import deepcopy
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from pymongo.errors import DuplicateKeyError
from test_security_phase1 import exchange

from app.core.errors import NuvlyError, register_exception_handlers
from app.core.security_headers import SecurityHeadersMiddleware
from app.modules.auth import dependencies
from app.modules.roadmap import routes


class Collection:
    def __init__(self):
        self.document = None
        self.writes = 0

    def find_one(self, _query):
        return deepcopy(self.document)

    def find_one_and_update(self, query, update, *, upsert, return_document):
        if self.document and self.document["revision"] != query["revision"]:
            if upsert:
                raise DuplicateKeyError("existing roadmap")
            return None
        if not self.document and not upsert:
            return None
        self.writes += 1
        self.document = {
            "_id": "web",
            "revision": query["revision"] + update["$inc"]["revision"],
            **deepcopy(update["$set"]),
        }
        return deepcopy(self.document)


@pytest.fixture
def setup(monkeypatch):
    collection = Collection()
    monkeypatch.setattr(routes, "get_database", lambda: SimpleNamespace(product_roadmaps=collection))

    def user(token, *, required_account_type):
        assert required_account_type == "internal"
        if token == "customer":
            raise NuvlyError("Forbidden", 403, "AUTH_SCOPE_FORBIDDEN")
        return {"id": "usr_" + token, "accountType": "internal", "internalRole": token}

    monkeypatch.setattr(dependencies.service, "get_user_from_token", user)
    app = FastAPI()
    register_exception_handlers(app)
    app.add_middleware(SecurityHeadersMiddleware, api_prefix="/api")
    app.include_router(routes.router, prefix="/api")
    return app, collection


def call(app, method="GET", token="admin", body=None):
    return exchange(
        app,
        method,
        "/api/admin/roadmap/web",
        {"authorization": "Bearer " + token} if token else {},
        body,
    )


@pytest.mark.parametrize("method", ["GET", "PUT"])
@pytest.mark.parametrize("token,status", [(None, 401), ("customer", 403), ("developer", 403)])
def test_roadmap_requires_admin_for_read_and_write(setup, method, token, status):
    app, collection = setup
    assert call(app, method, token, {"expectedRevision": 0, "items": routes.DEFAULT_ITEMS})[0] == status
    assert collection.writes == 0


def test_initial_list_does_not_write_and_is_private(setup):
    app, collection = setup
    status, headers, data = call(app)
    assert status == 200 and headers[b"cache-control"] == b"no-store"
    assert data["revision"] == 0 and len(data["items"]) == 11
    assert {item["status"] for item in data["items"]} == {"idea"}
    assert collection.writes == 0


def test_saved_edits_and_new_ideas_survive_new_reads(setup):
    app, collection = setup
    items = deepcopy(routes.DEFAULT_ITEMS)
    items[0].update(status="development", notes="Primera implementación")
    items.append({**items[0], "id": "WEB-new", "title": "Nueva idea"})
    status, _, saved = call(app, "PUT", body={"expectedRevision": 0, "items": items})
    assert status == 200 and saved["revision"] == 1 and saved["updatedAt"]
    assert "updatedBy" not in saved and "_id" not in saved
    assert call(app)[2] == saved
    assert collection.document["updatedBy"] == "usr_admin"
    assert collection.writes == 1
    status, _, saved = call(app, "PUT", body={"expectedRevision": 1, "items": items})
    assert status == 200 and saved["revision"] == 2


@pytest.mark.parametrize("stale_revision", [0, 1])
def test_stale_save_never_overwrites_another_administrator(setup, stale_revision):
    app, collection = setup
    payload = {"expectedRevision": 0, "items": deepcopy(routes.DEFAULT_ITEMS)}
    assert call(app, "PUT", body=payload)[0] == 200
    if stale_revision == 1:
        assert call(app, "PUT", body={**payload, "expectedRevision": 1})[0] == 200
    payload["expectedRevision"] = stale_revision
    payload["items"][0]["title"] = "Stale change"
    before = deepcopy(collection.document)
    status, _, data = call(app, "PUT", body=payload)
    assert status == 409 and data["error"]["code"] == "ROADMAP_CONFLICT"
    assert collection.document == before


@pytest.mark.parametrize("change", ["status", "blank", "duplicate", "extra", "revision"])
def test_invalid_writes_do_not_change_the_roadmap(setup, change):
    app, collection = setup
    payload = {"expectedRevision": 0, "items": deepcopy(routes.DEFAULT_ITEMS)}
    if change == "status":
        payload["items"][0]["status"] = "shipped"
    elif change == "blank":
        payload["items"][0]["title"] = "  "
    elif change == "duplicate":
        payload["items"].append(payload["items"][0])
    elif change == "extra":
        payload["items"][0]["commercialEnabled"] = True
    else:
        payload["expectedRevision"] = -1
    assert call(app, "PUT", body=payload)[0] == 422
    assert collection.writes == 0
