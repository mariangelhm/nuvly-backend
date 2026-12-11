from copy import deepcopy
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from pymongo.errors import DuplicateKeyError
from test_security_phase1 import exchange

from app.core.errors import NuvlyError, register_exception_handlers
from app.core.security_headers import SecurityHeadersMiddleware
from app.modules.auth import dependencies
from app.modules.domain.public_projection import public_experience
from app.modules.roadmap import template_reviews as routes


class Cursor(list):
    def limit(self, count):
        return self[:count]


class Collection:
    def __init__(self):
        self.documents = {}

    def find(self, query):
        return Cursor(deepcopy([row for row in self.documents.values() if row.get("kind") == query["kind"]]))

    def find_one_and_update(self, query, update, *, upsert, return_document):
        current = self.documents.get(query["_id"])
        if current and current["revision"] != query["revision"]:
            if upsert:
                raise DuplicateKeyError("stale review")
            return None
        if not current and not upsert:
            return None
        saved = {"_id": query["_id"], "revision": query["revision"] + 1, **deepcopy(update["$set"])}
        self.documents[query["_id"]] = saved
        return deepcopy(saved)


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


def call(app, method="GET", token="admin", key=None, body=None):
    return exchange(
        app,
        method,
        "/api/admin/template-reviews" + ("/" + key if key else ""),
        {"authorization": "Bearer " + token} if token else {},
        body,
    )


@pytest.mark.parametrize("method,key", [("GET", None), ("PUT", "local:website:web-lumiere-01")])
@pytest.mark.parametrize("token,status", [(None, 401), ("customer", 403), ("developer", 403)])
def test_requires_admin(setup, method, key, token, status):
    app, collection = setup
    assert call(app, method, token, key, {"expectedRevision": 0, "status": "approved", "notes": "private"})[0] == status
    assert not collection.documents


def test_independent_states_reload_conflict_and_private_projection(setup):
    app, collection = setup
    status, headers, data = call(app)
    assert status == 200 and data == [] and headers[b"cache-control"] == b"no-store"
    key = "local:website:web-lumiere-01"
    payload = {"expectedRevision": 0, "status": "approved", "notes": "INTERNAL-ONLY"}
    status, _, saved = call(app, "PUT", key=key, body=payload)
    assert status == 200 and saved["revision"] == 1
    assert call(app)[2] == [saved]
    assert "_id" not in saved and "updatedBy" not in saved
    before = deepcopy(collection.documents)
    assert call(app, "PUT", key=key, body=payload)[0] == 409
    assert collection.documents == before
    # Reviews never enter the template/customer/snapshot collections. Even an
    # accidental metadata copy cannot enter an existing public projection.
    document = {"id": "web", "templateStatus": "draft", "metadata": {"visualReview": saved, "catalogVisible": False}}
    public = public_experience(document)
    assert public["templateStatus"] == "draft"
    assert public["metadata"] == {"catalogVisible": False}
    assert "INTERNAL-ONLY" not in str(public)


@pytest.mark.parametrize(
    "change", [{"status": "published"}, {"notes": "x" * 6001}, {"expectedRevision": -1}, {"catalogVisible": True}]
)
def test_invalid_data_never_changes_commercial_settings(setup, change):
    app, collection = setup
    assert (
        call(app, "PUT", key="local:website:web-tempo-01", body={"expectedRevision": 0, "status": "pending", **change})[
            0
        ]
        == 422
    )
    assert not collection.documents
