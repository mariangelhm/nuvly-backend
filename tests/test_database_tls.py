from types import SimpleNamespace

from app.core import database


def test_mongo_client_requires_valid_certificate_and_hostname(monkeypatch):
    observed = {}
    client = object()

    def connect(uri, **kwargs):
        observed.update(uri=uri, **kwargs)
        return client

    monkeypatch.setattr(database, "_client", None)
    monkeypatch.setattr(
        database,
        "get_settings",
        lambda: SimpleNamespace(
            mongodb_uri="mongodb://localhost:1",
            mongodb_max_pool_size=20,
            mongodb_wait_queue_timeout_ms=5000,
            mongodb_server_selection_timeout_ms=20000,
            mongodb_connect_timeout_ms=20000,
            mongodb_socket_timeout_ms=20000,
        ),
    )
    monkeypatch.setattr(database, "MongoClient", connect)
    assert database.get_client() is client
    assert database.get_client() is client
    assert observed["tls"] is True
    assert observed["tlsAllowInvalidCertificates"] is False
    assert observed["tlsAllowInvalidHostnames"] is False
    assert observed["maxPoolSize"] == 20
    assert observed["waitQueueTimeoutMS"] == 5000
