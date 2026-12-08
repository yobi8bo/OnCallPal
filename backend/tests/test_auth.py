import json
import os
from pathlib import Path
from unittest import TestCase, skipUnless
from unittest.mock import patch
from uuid import uuid4

import psycopg
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from psycopg import sql
from sqlalchemy import create_engine

from app.auth import COOKIE
from app.main import app
from app.models import Account

ALEMBIC_CONFIG = Path(__file__).resolve().parents[1] / "alembic.ini"


@skipUnless(os.getenv("ONCALLPAL_TEST_POSTGRES") == "1", "requires a disposable PostgreSQL instance")
class AuthTest(TestCase):
    def create_test_schema(self):
        schema = f"test_auth_{uuid4().hex}"
        with psycopg.connect() as root_db:
            root_db.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
            root_db.commit()
            self.addCleanup(self.drop_test_schema, schema)
        return schema

    def configure_database(self, **settings):
        schema = self.create_test_schema()
        self.enterContext(patch.dict(os.environ, {
            "PGOPTIONS": f"-c search_path={schema}",
            "ONCALLPAL_USERNAME": "",
            "OPENAI_MODEL": "",
            **settings,
        }))

    def test_migration_adds_comments_once_and_startup_does_not_rewrite_them(self):
        def read_comments():
            with psycopg.connect() as db:
                rows = db.execute("""
                    SELECT c.relname, a.attname, d.description, d.xmin::text
                    FROM pg_description d JOIN pg_class c ON c.oid = d.objoid
                    LEFT JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum = d.objsubid
                    WHERE d.classoid = 'pg_class'::regclass AND c.relkind = 'r'
                        AND c.relnamespace = current_schema()::regnamespace
                """)
                return {(table, column): (comment, revision) for table, column, comment, revision in rows}

        self.configure_database()
        config = Config(str(ALEMBIC_CONFIG))
        command.upgrade(config, "head")
        command.check(config)
        initial = read_comments()
        self.assertEqual(len(initial), 40)
        with psycopg.connect() as db:
            db.execute("COMMENT ON TABLE oncallpal_users IS 'custom account table note'")
            db.execute("COMMENT ON COLUMN oncallpal_users.username IS 'custom username note'")
            db.execute("COMMENT ON COLUMN checkpoints.checkpoint IS NULL")
        edited = read_comments()
        self.assertEqual(len(edited), 39)
        command.upgrade(config, "head")
        with TestClient(app):
            self.assertEqual(read_comments(), edited)

    def test_migration_adopts_existing_tables_and_data(self):
        self.configure_database(ONCALLPAL_USERNAME="administrator", ONCALLPAL_PASSWORD="bootstrap-password")
        # Before Alembic, application tables were created directly from SQLModel metadata.
        legacy_engine = create_engine("postgresql+psycopg://")
        try:
            Account.metadata.create_all(legacy_engine)
        finally:
            legacy_engine.dispose()
        with TestClient(app) as legacy:
            self.assertEqual(self.login(legacy, "administrator", "bootstrap-password").status_code, 200)
            token = legacy.cookies.get(COOKIE)
            response = legacy.post("/api/v1/chat/stream", json={"message": "legacy alert"})
            self.assertIn("event: done", response.text)
        with psycopg.connect() as db:
            db.execute("COMMENT ON TABLE oncallpal_users IS 'legacy account note'")

        command.upgrade(Config(str(ALEMBIC_CONFIG)), "head")
        with TestClient(app) as upgraded:
            upgraded.cookies.set(COOKIE, token)
            self.assertEqual(upgraded.get("/api/v1/auth/me").json()["username"], "administrator")
            self.assertEqual(upgraded.get("/api/v1/sessions").json()["items"][0]["title"], "legacy alert")
        with psycopg.connect() as db:
            self.assertEqual(db.execute("SELECT version_num FROM alembic_version").fetchone()[0], "0002_schema_comments")
            self.assertEqual(db.execute("SELECT obj_description('oncallpal_users'::regclass)").fetchone()[0], "legacy account note")

    def test_migration_rejects_an_incompatible_existing_table(self):
        self.configure_database()
        with psycopg.connect() as db:
            db.execute("CREATE TABLE oncallpal_users (id text PRIMARY KEY)")
            db.execute("INSERT INTO oncallpal_users VALUES ('legacy row')")
        with self.assertRaisesRegex(RuntimeError, r"incompatible at oncallpal_users\.id"):
            command.upgrade(Config(str(ALEMBIC_CONFIG)), "head")
        with psycopg.connect() as db:
            self.assertEqual(db.execute("SELECT id FROM oncallpal_users").fetchone()[0], "legacy row")
            self.assertIsNone(db.execute("SELECT to_regclass('alembic_version')").fetchone()[0])

    def test_users_permissions_and_session_ownership(self):
        self.configure_database(ONCALLPAL_USERNAME="administrator", ONCALLPAL_PASSWORD="bootstrap-password")
        command.upgrade(Config(str(ALEMBIC_CONFIG)), "head")
        with TestClient(app) as admin:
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

            new_user = {
                "username": "operator", "password": "operator-password", "role": "operator",
            }
            result = admin.post(accounts, json=new_user)
            self.assertEqual(result.status_code, 201)
            self.assertNotIn("password_hash", result.json())
            user_id = result.json()["id"]
            self.assertEqual(admin.post(accounts, json=new_user).status_code, 409)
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
