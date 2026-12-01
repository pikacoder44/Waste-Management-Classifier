import importlib
import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import anyio

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


async def _asgi_request(
    app,
    method: str,
    path: str,
    headers: list[tuple[bytes, bytes]] | None = None,
    body: bytes = b"",
):
    req_headers = headers or [(b"host", b"localhost")]
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": b"",
        "headers": req_headers,
        "client": ("127.0.0.1", 12345),
        "server": ("localhost", 8000),
    }

    sent_body = False
    response_status = None
    response_headers: dict[str, str] = {}
    response_chunks: list[bytes] = []

    async def receive():
        nonlocal sent_body
        if not sent_body:
            sent_body = True
            return {"type": "http.request", "body": body, "more_body": False}
        return {"type": "http.disconnect"}

    async def send(message):
        nonlocal response_status
        if message["type"] == "http.response.start":
            response_status = message["status"]
            for k, v in message.get("headers", []):
                response_headers[k.decode("latin1").lower()] = v.decode("latin1")
        elif message["type"] == "http.response.body":
            response_chunks.append(message.get("body", b""))

    await app(scope, receive, send)
    return response_status, response_headers, b"".join(response_chunks)


def call_asgi(app, method: str, path: str, headers=None, body: bytes = b""):
    return anyio.run(_asgi_request, app, method, path, headers, body)


class TestDeploymentReadiness(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Load the app with unreachable MongoDB and missing Cloudinary/JWT secrets
        # to confirm /health and app startup do not require external services.
        cls._env_patch = patch.dict(
            os.environ,
            {
                "MONGO_URL": "mongodb://127.0.0.1:27017",
                "MONGO_DB_NAME": "waste_classifier",
                "SECRET_KEY": "",
                "CLOUDINARY_CLOUD_NAME": "",
                "CLOUDINARY_API_KEY": "",
                "CLOUDINARY_API_SECRET": "",
                "ALLOWED_HOSTS": "render-test.onrender.com,*",
                "RENDER_EXTERNAL_HOSTNAME": "auto-render.onrender.com",
                "FRONTEND_URL": "https://frontend.example.com/",
                "CORS_ORIGINS": "https://extra.example.com,*",
            },
            clear=False,
        )
        cls._dotenv_patch = patch("dotenv.load_dotenv", return_value=False)
        cls._env_patch.start()
        cls._dotenv_patch.start()

        import app.main as main_module

        cls.main = importlib.reload(main_module)
        cls.app = cls.main.app

    @classmethod
    def tearDownClass(cls):
        cls._dotenv_patch.stop()
        cls._env_patch.stop()

    def test_health_endpoint_returns_ok_without_mongo_or_cloudinary(self):
        status, headers, raw_body = call_asgi(
            self.app,
            "GET",
            "/health",
            headers=[(b"host", b"localhost")],
        )
        self.assertEqual(status, 200)
        payload = json.loads(raw_body.decode("utf-8"))
        self.assertEqual(payload, {"status": "ok"})
        # Ensure no sensitive keys or environment info are exposed
        self.assertNotIn("MONGO_URL", raw_body.decode("utf-8"))
        self.assertNotIn("SECRET_KEY", raw_body.decode("utf-8"))

    def test_health_head_returns_200_with_empty_body(self):
        status, _, raw_body = call_asgi(
            self.app,
            "HEAD",
            "/health",
            headers=[(b"host", b"auto-render.onrender.com")],
        )
        self.assertEqual(status, 200)
        self.assertEqual(raw_body, b"")

    def test_root_endpoint_preserved(self):
        status, _, raw_body = call_asgi(
            self.app,
            "GET",
            "/",
            headers=[(b"host", b"localhost")],
        )
        self.assertEqual(status, 200)
        self.assertEqual(
            json.loads(raw_body.decode("utf-8")),
            {"message": "Waste Classifier API is running"},
        )

    def test_trusted_hosts_allow_configured_and_reject_unknown(self):
        for allowed_host in (
            b"localhost",
            b"127.0.0.1:10000",
            b"render-test.onrender.com",
            b"auto-render.onrender.com",
        ):
            status, _, _ = call_asgi(
                self.app,
                "GET",
                "/health",
                headers=[(b"host", allowed_host)],
            )
            self.assertEqual(status, 200, f"Expected 200 for host {allowed_host!r}")

        status, _, _ = call_asgi(
            self.app,
            "GET",
            "/health",
            headers=[(b"host", b"evil.example.com")],
        )
        self.assertEqual(status, 400)
        self.assertNotIn("*", self.main._get_allowed_hosts())

    def test_cors_origins_configuration_and_wildcard_exclusion(self):
        origins = self.main._get_cors_origins()
        self.assertIn("http://localhost:3000", origins)
        self.assertIn("https://waste-management-classifier.vercel.app", origins)
        self.assertIn("https://frontend.example.com", origins)
        self.assertIn("https://extra.example.com", origins)
        self.assertNotIn("*", origins)

        status, headers, _ = call_asgi(
            self.app,
            "GET",
            "/health",
            headers=[
                (b"host", b"auto-render.onrender.com"),
                (b"origin", b"https://frontend.example.com"),
            ],
        )
        self.assertEqual(status, 200)
        self.assertEqual(
            headers.get("access-control-allow-origin"),
            "https://frontend.example.com",
        )

        status, headers, _ = call_asgi(
            self.app,
            "GET",
            "/health",
            headers=[
                (b"host", b"auto-render.onrender.com"),
                (b"origin", b"https://disallowed.example.com"),
            ],
        )
        self.assertEqual(status, 200)
        self.assertIsNone(headers.get("access-control-allow-origin"))

    def test_missing_env_configuration_raises_clear_errors(self):
        from app.api.routes import auth_routes
        from app.core import config
        from app.services import cloudinary_image_service

        with patch.object(config, "SECRET_KEY", None), patch.dict(
            os.environ, {"SECRET_KEY": ""}, clear=False
        ):
            with self.assertRaises(RuntimeError) as ctx:
                auth_routes.create_access_token({"user_id": "123"})
            self.assertIn("SECRET_KEY", str(ctx.exception))

        with patch.dict(
            os.environ,
            {
                "CLOUDINARY_CLOUD_NAME": "",
                "CLOUDINARY_API_KEY": "",
                "CLOUDINARY_API_SECRET": "",
            },
            clear=False,
        ), patch("cloudinary.config", return_value=type("Cfg", (), {"cloud_name": None, "api_key": None, "api_secret": None})()):
            with self.assertRaises(RuntimeError) as ctx:
                cloudinary_image_service.upload_image_bytes(b"abc", folder="test")
            self.assertIn("CLOUDINARY_CLOUD_NAME", str(ctx.exception))

        import app.database.connection as db_conn

        with patch.dict(os.environ, {"MONGO_URL": ""}, clear=False):
            with self.assertRaises(ValueError) as ctx:
                importlib.reload(db_conn)
            self.assertIn("MONGO_URL", str(ctx.exception))
        # Restore valid dummy MONGO_URL on connection module reload
        with patch.dict(
            os.environ, {"MONGO_URL": "mongodb://127.0.0.1:27017"}, clear=False
        ):
            importlib.reload(db_conn)

    def test_existing_routes_still_registered_and_auth_check_intact(self):
        paths = {route.path for route in self.app.routes}
        for expected in (
            "/health",
            "/",
            "/auth/register",
            "/auth/login",
            "/auth/logout",
            "/classification/analyze",
            "/classification/history",
            "/admin/datasets",
        ):
            self.assertIn(expected, paths)

        # Unauthenticated /classification/analyze with multipart image still fails with 401
        boundary = b"----TestBoundary"
        body = (
            b"------TestBoundary\r\n"
            b'Content-Disposition: form-data; name="file"; filename="test.png"\r\n'
            b"Content-Type: image/png\r\n\r\n"
            b"fakeimagebytes\r\n"
            b"------TestBoundary--\r\n"
        )
        status, _, raw_body = call_asgi(
            self.app,
            "POST",
            "/classification/analyze",
            headers=[
                (b"host", b"localhost"),
                (b"content-type", b"multipart/form-data; boundary=----TestBoundary"),
                (b"content-length", str(len(body)).encode("ascii")),
            ],
            body=body,
        )
        self.assertEqual(status, 401)
        self.assertIn("Access token not found", raw_body.decode("utf-8"))

    def _make_admin_headers(self, extra_headers=None):
        from app.api.routes import auth_routes
        from app.core import config

        with patch.object(config, "SECRET_KEY", "test-secret-key-at-least-32-bytes"):
            token = auth_routes.create_access_token(
                {"sub": "admin", "role": "admin", "user_id": "507f1f77bcf86cd799439011"}
            )
        headers = [
            (b"host", b"localhost"),
            (b"authorization", f"Bearer {token}".encode("ascii")),
        ]
        if extra_headers:
            headers.extend(extra_headers)
        return headers

    def test_routes_return_503_when_collections_are_none(self):
        from app.api.routes import admin_routes, auth_routes, classification_routes
        from app.core import config
        from app.utils import auth_utils

        json_headers = [
            (b"host", b"localhost"),
            (b"content-type", b"application/json"),
        ]
        auth_payload = json.dumps(
            {"username": "testuser", "password": "password123", "role": "user"}
        ).encode("utf-8")

        with patch.object(auth_routes, "user_collection", None), patch.object(
            classification_routes, "waste_records_collection", None
        ), patch.object(auth_utils, "user_collection", None), patch.object(
            admin_routes, "dataset_collection", None
        ), patch.object(
            admin_routes, "model_evaluation_collection", None
        ), patch.object(
            admin_routes, "waste_records_collection", None
        ), patch.object(
            config, "SECRET_KEY", "test-secret-key-at-least-32-bytes"
        ):
            # /health remains unaffected
            status, _, _ = call_asgi(self.app, "GET", "/health")
            self.assertEqual(status, 200)

            # Auth routes
            for path in ("/auth/register", "/auth/login"):
                status, _, _ = call_asgi(
                    self.app, "POST", path, headers=json_headers, body=auth_payload
                )
                self.assertEqual(status, 503, path)

            # Unauthenticated classification routes still return 401 when DB is unavailable
            analyze_body = b"------B\r\nContent-Disposition: form-data; name=\"file\"; filename=\"a.png\"\r\nContent-Type: image/png\r\n\r\nx\r\n------B--\r\n"
            status, _, _ = call_asgi(
                self.app,
                "POST",
                "/classification/analyze",
                headers=[
                    (b"host", b"localhost"),
                    (b"content-type", b"multipart/form-data; boundary=----B"),
                ],
                body=analyze_body,
            )
            self.assertEqual(status, 401)

            for method, path in (
                ("GET", "/classification/history"),
                ("DELETE", "/classification/history/507f1f77bcf86cd799439011"),
            ):
                status, _, _ = call_asgi(self.app, method, path)
                self.assertEqual(status, 401, f"Expected 401 for unauthenticated {method} {path}")

            # Authenticated classification routes return 503 when DB is unavailable
            auth_headers = self._make_admin_headers()
            auth_multipart_headers = self._make_admin_headers(
                [(b"content-type", b"multipart/form-data; boundary=----B")]
            )
            status, _, _ = call_asgi(
                self.app,
                "POST",
                "/classification/analyze",
                headers=auth_multipart_headers,
                body=analyze_body,
            )
            self.assertEqual(status, 503)

            for method, path in (
                ("GET", "/classification/history"),
                ("DELETE", "/classification/history/507f1f77bcf86cd799439011"),
            ):
                status, _, _ = call_asgi(self.app, method, path, headers=auth_headers)
                self.assertEqual(status, 503, f"Expected 503 for authenticated {method} {path}")

            # Unauthenticated admin route still returns 401
            status, _, _ = call_asgi(self.app, "GET", "/admin/datasets")
            self.assertEqual(status, 401)

            # Authenticated admin routes return 503 when user_collection is None
            admin_headers = self._make_admin_headers()
            status, _, _ = call_asgi(
                self.app, "GET", "/admin/datasets", headers=admin_headers
            )
            self.assertEqual(status, 503)

            # Authenticated admin routes with user lookup succeeding, but target collection None
            fake_users = type(
                "FakeUsers",
                (),
                {"find_one": lambda self, q: {"_id": "507f1f77bcf86cd799439011", "role": "admin"}},
            )()
            with patch.object(auth_utils, "user_collection", fake_users):
                admin_json_headers = self._make_admin_headers(
                    [(b"content-type", b"application/json")]
                )
                cases = [
                    ("GET", "/admin/datasets", admin_headers, b""),
                    ("GET", "/admin/dataset/507f1f77bcf86cd799439011", admin_headers, b""),
                    (
                        "POST",
                        "/admin/dataset/upload",
                        admin_json_headers,
                        json.dumps({"datasetName": "ds", "images": [{"filename": "a.png", "label": "plastic", "fileData": "ZmFrZQ=="}]}).encode(),
                    ),
                    (
                        "PUT",
                        "/admin/dataset/update",
                        admin_json_headers,
                        json.dumps({"dataset_id": "507f1f77bcf86cd799439011", "new_name": "ds2"}).encode(),
                    ),
                    (
                        "DELETE",
                        "/admin/dataset/delete",
                        admin_json_headers,
                        json.dumps({"dataset_id": "507f1f77bcf86cd799439011"}).encode(),
                    ),
                    ("POST", "/admin/model/retrain", admin_headers, b""),
                    ("POST", "/admin/model/evaluate", admin_headers, b""),
                    ("GET", "/admin/model/evaluation/latest", admin_headers, b""),
                    ("GET", "/admin/classification/history", admin_headers, b""),
                    (
                        "DELETE",
                        "/admin/classification/history/507f1f77bcf86cd799439011",
                        admin_headers,
                        b"",
                    ),
                ]
                for method, path, hdrs, body in cases:
                    status, _, _ = call_asgi(self.app, method, path, headers=hdrs, body=body)
                    self.assertEqual(status, 503, f"Expected 503 for {method} {path}, got {status}")

    def test_routes_return_503_on_pymongo_error(self):
        from pymongo.errors import ServerSelectionTimeoutError

        from app.api.routes import admin_routes, auth_routes, classification_routes
        from app.core import config
        from app.utils import auth_utils

        class FailingCursor:
            def sort(self, *args, **kwargs):
                return self

            def limit(self, *args, **kwargs):
                return self

            def __iter__(self):
                raise ServerSelectionTimeoutError("timeout")

        class FailingCollection:
            def find_one(self, *args, **kwargs):
                raise ServerSelectionTimeoutError("timeout")

            def find(self, *args, **kwargs):
                return FailingCursor()

            def insert_one(self, *args, **kwargs):
                raise ServerSelectionTimeoutError("timeout")

        failing = FailingCollection()
        fake_users = type(
            "FakeUsers",
            (),
            {"find_one": lambda self, q: {"_id": "507f1f77bcf86cd799439011", "role": "admin"}},
        )()

        json_headers = [(b"host", b"localhost"), (b"content-type", b"application/json")]
        auth_payload = json.dumps(
            {"username": "testuser", "password": "password123", "role": "user"}
        ).encode("utf-8")

        with patch.object(auth_routes, "user_collection", failing), patch.object(
            classification_routes, "waste_records_collection", failing
        ), patch.object(auth_utils, "user_collection", fake_users), patch.object(
            admin_routes, "dataset_collection", failing
        ), patch.object(
            admin_routes, "model_evaluation_collection", failing
        ), patch.object(
            admin_routes, "waste_records_collection", failing
        ), patch.object(
            config, "SECRET_KEY", "test-secret-key-at-least-32-bytes"
        ):
            for path in ("/auth/register", "/auth/login"):
                status, _, _ = call_asgi(
                    self.app, "POST", path, headers=json_headers, body=auth_payload
                )
                self.assertEqual(status, 503, path)

            for method, path in (
                ("GET", "/classification/history"),
                ("DELETE", "/classification/history/507f1f77bcf86cd799439011"),
            ):
                status, _, _ = call_asgi(self.app, method, path)
                self.assertEqual(status, 401, f"Expected 401 on PyMongoError without auth for {method} {path}")

            admin_headers = self._make_admin_headers()
            for method, path in (
                ("GET", "/classification/history"),
                ("DELETE", "/classification/history/507f1f77bcf86cd799439011"),
                ("GET", "/admin/datasets"),
                ("GET", "/admin/dataset/507f1f77bcf86cd799439011"),
                ("GET", "/admin/model/evaluation/latest"),
                ("GET", "/admin/classification/history"),
            ):
                status, _, _ = call_asgi(self.app, method, path, headers=admin_headers)
                self.assertEqual(status, 503, f"{method} {path}")


if __name__ == "__main__":
    unittest.main()
