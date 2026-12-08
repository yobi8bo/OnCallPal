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
            # Both clients use the event loop that owns the app's checkpointer.
            operator.portal = admin.portal
            self.addCleanup(operator.close)
            session_api = "/api/v1/sessions"
            chat_api = "/api/v1/chat/stream"
            accounts = "/api/v1/admin/users"
            password_api = "/api/v1/auth/password"
            password_change = {
                "current_password": "operator-password",
                "new_password": "operator-new-password",
                "confirm_password": "operator-new-password",
            }
            self.assertEqual(operator.get(accounts).status_code, 401)
            self.assertEqual(operator.get(session_api).status_code, 401)
            self.assertEqual(operator.post(password_api, json=password_change).status_code, 401)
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

            self.assertEqual(operator.get(session_api).json(), {"items": [], "has_more": False})
            new_result = admin.post(chat_api, json={"message": "second\n alert"})
            events = [line[6:] for line in new_result.text.splitlines() if line.startswith("data: ")]
            newest_thread = json.loads(events[-1])["thread_id"]
            first_page = admin.get(session_api, params={"limit": 1}).json()
            self.assertTrue(first_page["has_more"])
            self.assertEqual(first_page["items"][0]["thread_id"], newest_thread)
            self.assertEqual(first_page["items"][0]["title"], "second alert")
            second_page = admin.get(session_api, params={"limit": 1, "offset": 1}).json()
            self.assertFalse(second_page["has_more"])
            self.assertEqual(second_page["items"][0]["thread_id"], thread)
            follow_up = admin.post(chat_api, json={"message": "follow-up", "thread_id": thread})
            self.assertIn("event: done", follow_up.text)
            self.assertEqual(
                [(item["thread_id"], item["title"]) for item in admin.get(session_api).json()["items"]],
                [(thread, "test"), (newest_thread, "second alert")],
            )
            operator_result = operator.post(chat_api, json={"message": "operator alert"})
            self.assertIn("event: done", operator_result.text)
            self.assertEqual(len(admin.get(session_api).json()["items"]), 2)
            self.assertEqual([item["title"] for item in operator.get(session_api).json()["items"]], ["operator alert"])

            result = operator.post(password_api, json={**password_change, "current_password": "wrong"})
            self.assertEqual((result.status_code, result.json()["detail"]), (400, "原密码错误。"))
            result = operator.post(password_api, json={**password_change, "confirm_password": "different"})
            self.assertEqual((result.status_code, result.json()["detail"]), (400, "两次输入的新密码不一致。"))
            result = operator.post(password_api, json={**password_change, "new_password": "shortpw"})
            self.assertEqual(result.status_code, 422)
            self.assertNotIn("shortpw", result.text)
            other_token = operator.cookies.get(COOKIE)
            operator.cookies.clear()
            self.assertEqual(self.login(operator, "operator", "operator-password").status_code, 200)
            self.assertEqual(operator.post(password_api, json=password_change).status_code, 204)
            self.assertEqual(operator.get("/api/v1/auth/me").status_code, 200)
            self.assertEqual(operator.get("/api/v1/auth/me", headers={"Cookie": f"{COOKIE}={other_token}"}).status_code, 401)
            self.assertEqual(self.login(operator, "operator", "operator-password").status_code, 401)
            self.assertEqual(self.login(operator, "operator", "operator-new-password").status_code, 200)

            self.assertEqual(admin.patch(f"{accounts}/{user_id}", json={"role": "admin", "enabled": True}).status_code, 200)
            self.assertEqual(operator.get(accounts).status_code, 200)
            self.assertEqual(admin.patch(f"{accounts}/{user_id}", json={"role": "operator", "enabled": False}).status_code, 200)
            self.assertEqual(operator.get("/api/v1/auth/me").status_code, 401)
            self.assertEqual(self.login(operator, "operator", "operator-new-password").status_code, 401)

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
