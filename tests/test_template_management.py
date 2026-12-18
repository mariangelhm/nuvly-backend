from app.modules.domain import studio_routes as routes
from fastapi import Response


def test_admin_inventory_projects_metadata_without_page_documents(monkeypatch):
    class Cursor:
        def sort(self, field, direction):
            assert (field, direction) == ('id', 1)
            return self

        def skip(self, value):
            assert value == 100
            return self

        def limit(self, value):
            assert value == 100
            return [{'id': 'template-1'}]

    class Collection:
        def find(self, query, fields):
            assert query == {}
            assert fields['_id'] == 0
            assert fields['metadata.localPresetId'] == 1
            assert fields['publishedSnapshotId'] == 1
            assert not any(key in fields for key in ('blocks', 'pages', 'content', 'metadata'))
            return Cursor()

    monkeypatch.setattr(routes, 'get_database', lambda: {routes.WEBSITE_TEMPLATE_CONFIG.collection: Collection()})
    response = Response()
    assert routes.list_admin_web_templates(response=response, limit=100, skip=100, user={'internalRole': 'admin'}) == [{'id': 'template-1'}]
    assert response.headers['Cache-Control'] == 'no-store'


def test_admin_inventory_requires_admin_dependency():
    from app.modules.auth.dependencies import get_current_admin_user
    route = next(route for route in routes.admin_router.routes if route.path.endswith('/web-templates'))
    assert any(dependency.call is get_current_admin_user for dependency in route.dependant.dependencies)
