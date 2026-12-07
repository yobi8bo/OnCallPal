import json
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch
from uuid import uuid4

import psycopg
from fastapi.testclient import TestClient
from psycopg import sql

from app.auth import COOKIE
from app.main import app


@skipUnless(os.getenv("ONCALLPAL_TEST_POSTGRES") == "1", "requires a disposable PostgreSQL instance")
class AuthTest(TestCase):
    def test_users_permissions_and_session_ownership(self):
        schema = f"test_auth_{uuid4().hex}"
        with psycopg.connect() as root_db:
            root_db.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
            root_db.commit()
            self.addCleanup(self.drop_test_schema, schema)

        with patch.dict(os.environ, {
            "PGOPTIONS": f"-c search_path={schema}",
            "ONCALLPAL_USERNAME": "administrator",
            "ONCALLPAL_PASSWORD": "bootstrap-password",
            "OPENAI_MODEL": "",
        }), TestClient(app) as admin:
            operator = TestClient(app)
            self.addCleanup(operator.close)
            session_api = "/api/v1/sessions"
            chat_api = "/api/v1/chat/stream"
            accounts = "/api/v1/admin/users"
            self.assertEqual(operator.get(accounts).status_code, 401)
            self.assertEqual(operator.post(chat_api, json={"message": "test"}).status_code, 401)
            self.assertEqual(self.login(admin, "administrator", "wrong").status_code, 401)
            result = self.login(admin, "administrator", "bootstrap-password")
            self.assertEqual(result.status_code, 200)
            self.assertIn("HttpOnly", result.headers["set-cookie"])

            result = admin.post(accounts, json={
                "username": "operator", "password": "operator-password", "role": "operator",
            })
            self.assertEqual(result.status_code, 201)
            self.assertNotIn("password_hash", result.json())
            user_id = result.json()["id"]
            self.assertEqual(len(admin.get(accounts).json()), 2)
            self.assertEqual(self.login(operator, "operator", "operator-password").status_code, 200)
            self.assertEqual(operator.get(accounts).status_code, 403)
            self.assertEqual(operator.patch(f"{accounts}/{user_id}", json={"role": "admin", "enabled": True}).status_code, 403)

            result = admin.post(chat_api, json={"message": "test"})
            events = [line[6:] for line in result.text.splitlines() if line.startswith("data: ")]
            thread = json.loads(events[-1])["thread_id"]
            self.assertEqual(admin.get(f"{session_api}/{thread}").status_code, 200)
            self.assertEqual(operator.get(f"{session_api}/{thread}").status_code, 404)
            self.assertIn("SESSION_NOT_FOUND", operator.post(
                chat_api, json={"message": "test", "thread_id": thread}
            ).text)

            self.assertEqual(admin.patch(f"{accounts}/{user_id}", json={"role": "admin", "enabled": True}).status_code, 200)
            self.assertEqual(operator.get(accounts).status_code, 200)
            self.assertEqual(admin.patch(f"{accounts}/{user_id}", json={"role": "operator", "enabled": False}).status_code, 200)
            self.assertEqual(operator.get("/api/v1/auth/me").status_code, 401)
            self.assertEqual(self.login(operator, "operator", "operator-password").status_code, 401)

            token = admin.cookies.get(COOKIE)
            self.assertEqual(admin.post("/api/v1/auth/logout").status_code, 204)
            self.assertEqual(admin.get("/api/v1/auth/me", headers={"Cookie": f"{COOKIE}={token}"}).status_code, 401)

    @staticmethod
    def login(client, username, password):
        return client.post("/api/v1/auth/login", json={"username": username, "password": password})

    @staticmethod
    def drop_test_schema(schema):
        with psycopg.connect() as db:
            db.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))
