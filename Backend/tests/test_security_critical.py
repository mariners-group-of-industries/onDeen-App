"""Regression tests for the critical security fixes (admin gate, token contents,
utility endpoints, upload restrictions, CORS)."""
import base64
import json
import os
import tempfile
import time
import unittest
from unittest.mock import patch

os.environ["ONDEEN_LOCAL"] = "1"
os.environ["ENABLE_SCHEDULER"] = "false"
os.environ["DATABASE_URL"] = "sqlite:///:memory:"
os.environ["RATELIMIT_STORAGE_URI"] = "memory://"
os.environ.setdefault("SECRET_KEY", "local-test-secret")
os.environ.setdefault("JWT_SECRET_KEY", "local-test-jwt-secret")

import jwt  # noqa: E402
from cryptography.hazmat.backends import default_backend  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import rsa  # noqa: E402
from jwt.algorithms import RSAAlgorithm  # noqa: E402
from werkzeug.security import generate_password_hash  # noqa: E402

from app import on_deen  # noqa: E402
from app import db  # noqa: E402
from app.models.users import Users  # noqa: E402
from app.repositories.user import user as user_repo  # noqa: E402
from app.services.customer.customer import CustomerService  # noqa: E402
from app.services.organizer.organizer import OrganizerService  # noqa: E402
from app.services.customer.social import SocialService  # noqa: E402
from app.utils.custom_exception import ServiceError  # noqa: E402

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8"
    "/x8AAwMCAO+/p9sAAAAASUVORK5CYII="
)


def _claims(token):
    payload = token.split(".")[1]
    payload += "=" * (-len(payload) % 4)
    return json.loads(base64.urlsafe_b64decode(payload))


class SecurityCriticalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.upload_root = tempfile.TemporaryDirectory()
        os.environ["UPLOAD_ROOT"] = cls.upload_root.name
        os.environ["UPLOAD_PUBLIC_BASE_URL"] = "http://local.test"
        cls.app = on_deen()
        cls.client = cls.app.test_client()
        with cls.app.app_context():
            db.create_all()
            cls.admin_token = cls._make_user(91001, role_type=1, email="sec-admin@local.test")
            cls.customer_token = cls._make_user(91002, role_type=2, email="sec-customer@local.test")
            cls.organiser_token = cls._make_user(91003, role_type=3, email="sec-org@local.test")

    @classmethod
    def tearDownClass(cls):
        cls.upload_root.cleanup()

    @classmethod
    def _make_user(cls, user_id, role_type, email):
        account = Users(
            id=user_id,
            role_type=role_type,
            first_name="Security",
            last_name="Test",
            country_code="+44",
            mobile_number=str(770000000 + user_id),
            email_id=email,
            password=generate_password_hash("correct horse", method="pbkdf2:sha256"),
            status=1,
        )
        db.session.add(account)
        db.session.commit()
        return user_repo.generate_token(account, role_type)

    def _bearer(self, token):
        return {"Authorization": f"Bearer {token}"}

    # Admin API -----------------------------------------------------------

    def test_admin_routes_reject_anonymous_requests(self):
        for path in (
            "/admin_app/customer/get_by_id",
            "/admin_app/customer/delete",
            "/admin_app/organizer/delete",
            "/admin_app/customer/get_all",
        ):
            response = self.client.post(path, json={"id": 91002})
            self.assertEqual(response.status_code, 403, path)

    def test_admin_routes_reject_customer_and_organiser_tokens(self):
        for token in (self.customer_token, self.organiser_token):
            response = self.client.post(
                "/admin_app/customer/get_all", json={"page": 1}, headers=self._bearer(token)
            )
            self.assertEqual(response.status_code, 403)

    def test_admin_routes_accept_admin_token(self):
        response = self.client.post(
            "/admin_app/customer/get_by_id", json={"id": 91002}, headers=self._bearer(self.admin_token)
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.get_json()["status"])

    def test_admin_login_stays_public(self):
        response = self.client.post(
            "/admin_app/admin/login", json={"email_id": "nobody@local.test", "password": "wrong-pass"}
        )
        self.assertNotEqual(response.status_code, 403)

    # Account takeover and OTP ---------------------------------------------

    def test_public_speaker_register_cannot_overwrite_another_account(self):
        from app.services.speaker.speaker import SpeakerService

        body = {
            "id": 91003,
            "email_id": "attacker@local.test",
            "mobile_number": "700000999",
            "country_code": "+44",
            "password": "attacker-pass",
        }
        with self.app.test_request_context(json=body):
            result = SpeakerService.register(body, None, role_type=4)
            self.assertIn("Not allowed to update this account", str(result))
            victim = db.session.get(Users, 91003)
            db.session.refresh(victim)
            self.assertEqual(victim.email_id, "sec-org@local.test")
            # A signed-in user may not target someone else either.
            result = SpeakerService.register(body, "91002", role_type=4)
            self.assertIn("Not allowed to update this account", str(result))

    def test_otp_locks_after_repeated_wrong_codes(self):
        mobile, code = "700012345", "+44"
        with self.app.test_request_context():
            sent = user_repo.send_otp({"mobile_number": mobile, "country_code": code}, 2)
            right = sent.otp
            wrong = "000000" if right != "000000" else "111111"
            for _ in range(5):
                self.assertIn("error", user_repo.verify_otp(mobile, wrong, 2, code))
            # The right code no longer works once the contact is locked.
            self.assertIn("error", user_repo.verify_otp(mobile, right, 2, code))

    def test_email_otp_locks_after_repeated_wrong_codes(self):
        email = "otp-lock@local.test"
        with self.app.test_request_context():
            right = user_repo.send_otp({"email_id": email}, 3).otp
            wrong = "000000" if right != "000000" else "111111"
            for _ in range(5):
                self.assertIn("error", user_repo.email_verify_otp(email, wrong, 3))
            self.assertIn("error", user_repo.email_verify_otp(email, right, 3))

    def test_customer_registration_requires_a_verified_contact(self):
        body = {
            "first_name": "New",
            "last_name": "Customer",
            "email_id": "new-customer@local.test",
            "mobile_number": "700055555",
            "country_code": "+44",
            "password": "Str0ng!pass",
        }
        with self.app.test_request_context(json=body):
            refused = CustomerService.register(dict(body), None)
            self.assertIn("verify your mobile number or email", str(refused))
            self.assertIsNone(Users.query.filter_by(email_id=body["email_id"]).first())

            code = user_repo.send_otp({"mobile_number": body["mobile_number"], "country_code": "+44"}, 2).otp
            self.assertNotIsInstance(user_repo.verify_otp(body["mobile_number"], code, 2, "+44"), dict)
            accepted = CustomerService.register(dict(body), None)
            self.assertIn("access_token", accepted)
            # Free the auto-assigned id other tests insert explicitly.
            Users.query.filter_by(email_id=body["email_id"]).delete()
            db.session.commit()

    def test_organiser_cannot_delete_or_read_attendance_of_another_organisers_event(self):
        from datetime import datetime as dt, time as tm
        from app.models.category import Category
        from app.models.event import Event

        with self.app.app_context():
            if not db.session.get(Category, 95001):
                db.session.add(Category(id=95001, title="Sec category", home_view=True))
            db.session.add(Event(
                id=95001, user_id=91003, title="Owner listing", category_id=95001,
                start_date=dt(2027, 1, 10), end_date=dt(2027, 1, 10), start_time=tm(18, 0), end_time=tm(19, 0),
                event_type=1, price_type=0, price=0, location_type=1, available=10, booked=0,
                quantity_per_user=1, ticket_type=0, qrcode_type=0, occusr_type=1,
                time_zone="Europe/London", status=1, created_by=91003, updated_by=91003,
            ))
            db.session.commit()
            other = self._make_user(91005, role_type=3, email="sec-other-org@local.test")

        attendance = self.client.post(
            "/organizer_app/event/participant_attendance", json={"event_id": 95001}, headers=self._bearer(other)
        ).get_json()
        self.assertIs(attendance["status"], False)
        self.assertNotIn("participant_list", json.dumps(attendance))

        for body in ({"id": 95001, "type": 1}, {"id": 1, "type": 2, "event_id": 95001}):
            deleted = self.client.delete(
                "/organizer_app/event/delete", json=body, headers=self._bearer(other)
            ).get_json()
            self.assertIs(deleted["status"], False, body)
        with self.app.app_context():
            self.assertEqual(db.session.get(Event, 95001).status, 1)

        owner = self.client.post(
            "/organizer_app/event/participant_attendance", json={"event_id": 95001}, headers=self._bearer(self.organiser_token)
        ).get_json()
        self.assertIs(owner["status"], True)

    # Token contents ------------------------------------------------------

    def test_login_token_does_not_contain_password_hash(self):
        claims = _claims(self.customer_token)
        self.assertNotIn("password", claims)
        self.assertNotIn("pbkdf2", json.dumps(claims))
        self.assertIn("pwd_fp", claims)

    def test_password_change_invalidates_existing_token(self):
        with self.app.app_context():
            account = Users(
                id=91004, role_type=1, first_name="Rotate", last_name="Admin", country_code="+44",
                mobile_number="770091004", email_id="sec-rotate@local.test",
                password=generate_password_hash("first", method="pbkdf2:sha256"), status=1,
            )
            db.session.add(account)
            db.session.commit()
            token = user_repo.generate_token(account, 1)
            ok = self.client.post("/admin_app/customer/get_by_id", json={"id": 91002}, headers=self._bearer(token))
            self.assertEqual(ok.status_code, 200)
            account.password = generate_password_hash("second", method="pbkdf2:sha256")
            db.session.commit()
            stale = self.client.post("/admin_app/customer/get_by_id", json={"id": 91002}, headers=self._bearer(token))
            self.assertEqual(stale.status_code, 403)

    def test_tokens_without_fingerprint_are_rejected(self):
        from flask_jwt_extended import create_access_token
        from app.utils.crypto_utils import encrypt_value

        with self.app.app_context():
            forged = create_access_token(
                identity="x",
                additional_claims={"token_type": "login", "status": 1, "role_type": 1,
                                   "custom_claims": encrypt_value(91001)},
            )
        response = self.client.post("/admin_app/customer/get_all", json={}, headers=self._bearer(forged))
        self.assertEqual(response.status_code, 403)

    # Utility endpoints ---------------------------------------------------

    def test_push_and_cache_endpoints_require_admin(self):
        for method, path in (
            ("post", "/push_notification"),
            ("post", "/push_notification_user"),
            ("post", "/push_notification_org"),
            ("get", "/delete_all_ondeen_keys"),
        ):
            anonymous = getattr(self.client, method)(path, json={})
            self.assertEqual(anonymous.status_code, 403, path)
            customer = getattr(self.client, method)(path, json={}, headers=self._bearer(self.customer_token))
            self.assertEqual(customer.status_code, 403, path)

    def test_uploads_require_a_token(self):
        body = {"module": "profile", "filename": "a.png", "data": base64.b64encode(PNG).decode()}
        self.assertEqual(self.client.post("/upload_file", json=body).status_code, 403)
        image_body = {"module": "profile", "file": base64.b64encode(PNG).decode()}
        self.assertEqual(self.client.post("/image_upload", json=image_body).status_code, 403)

    def test_uploads_reject_unknown_modules(self):
        app_token = self.client.get("/generate_token").get_json()["access_token"]
        headers = {"Auth-Token": app_token}
        body = {"module": "../../app", "filename": "a.png", "data": base64.b64encode(PNG).decode()}
        self.assertEqual(self.client.post("/upload_file", json=body, headers=headers).status_code, 400)
        image_body = {"module": "static", "file": base64.b64encode(PNG).decode()}
        self.assertEqual(self.client.post("/image_upload", json=image_body, headers=headers).status_code, 400)

    def test_upload_accepts_app_token_and_login_token(self):
        app_token = self.client.get("/generate_token").get_json()["access_token"]
        body = {"module": "profile", "filename": "a.png", "data": base64.b64encode(PNG).decode()}
        self.assertEqual(self.client.post("/upload_file", json=body, headers={"Auth-Token": app_token}).status_code, 200)
        self.assertEqual(
            self.client.post("/upload_file", json=body, headers=self._bearer(self.customer_token)).status_code, 200
        )

    # Encryption key ------------------------------------------------------

    def test_crypto_key_is_not_hardcoded(self):
        from pathlib import Path

        source = (Path(__file__).resolve().parents[1] / "app" / "utils" / "crypto_utils.py").read_text()
        self.assertNotIn("hf2vagdZ", source)


class GoogleLoginTests(unittest.TestCase):
    """Google identity must come from a verified token, never the request body."""

    ROUTES = ("/customer_app/users/register_social", "/organizer_app/login/register_social")
    VERIFY = "app.services.customer.social.id_token.verify_oauth2_token"

    @classmethod
    def setUpClass(cls):
        cls.app = on_deen()
        cls.client = cls.app.test_client()
        with cls.app.app_context():
            db.create_all()
            for user_id, role in ((92002, 2), (92003, 3)):
                SecurityCriticalTests._make_user(user_id, role_type=role, email=f"google-{role}@local.test")

    def setUp(self):
        patcher = patch.dict(os.environ, {"GOOGLE_OAUTH_CLIENT_IDS": "web-client"})
        patcher.start()
        self.addCleanup(patcher.stop)

    @staticmethod
    def _identity(role, **changes):
        return {
            "aud": "web-client", "sub": f"google-sub-{role}", "email": f"google-{role}@local.test",
            "email_verified": True, "given_name": "Verified", **changes,
        }

    def _post(self, path, body):
        with self.app.app_context():
            headers = {"auth-token": self.client.get("/generate_token").get_json()["access_token"]}
        return self.client.post(path, json=body, headers=headers).get_json()

    def _assert_rejected(self, payload):
        self.assertIsNot(payload["status"], True)
        self.assertNotIn("access_token", json.dumps(payload))

    def test_claimed_email_without_a_token_is_rejected(self):
        for path, role in zip(self.ROUTES, (2, 3)):
            for provider in ("google", "google2"):
                for extra in ({}, {"access_token": "google-sub"}, {"access_token": "a.b.c"}):
                    self._assert_rejected(self._post(path, {
                        "provider": provider, "sub": "attacker", "email": f"google-{role}@local.test", **extra,
                    }))

    def test_wrong_audience_and_unverified_email_are_rejected(self):
        for path, role in zip(self.ROUTES, (2, 3)):
            for changes in ({"aud": "other-app"}, {"email_verified": False}):
                with patch(self.VERIFY, return_value=self._identity(role, **changes)):
                    self._assert_rejected(self._post(path, {"provider": "google", "access_token": "t"}))

    def test_verified_token_signs_in_and_ignores_the_claimed_email(self):
        for path, role in zip(self.ROUTES, (2, 3)):
            for provider in ("google", "google2"):
                with patch(self.VERIFY, return_value=self._identity(role)):
                    payload = self._post(path, {
                        "provider": provider, "access_token": "t", "sub": "attacker", "email": "victim@local.test",
                    })
                self.assertTrue(payload["status"], payload)
                self.assertTrue(payload["response"]["is_register"])
                self.assertIn("access_token", payload["response"])

    def test_registration_cannot_link_a_claimed_google_id(self):
        for service, body in (
            (CustomerService, {"provider": "google", "social_id": "victim-sub"}),
            (OrganizerService, {"provider": "google", "social_id": "victim-sub"}),
        ):
            with self.app.test_request_context(json=body), patch(
                "app.repositories.user.user.add_user_by_social_id"
            ) as link:
                result = service.register(body, None)
                self.assertIn("Google ID token is required", str(result))
                link.assert_not_called()


class AppleLoginTests(unittest.TestCase):
    """Apple identity must come from a token signed by Apple for this app."""

    @classmethod
    def setUpClass(cls):
        cls.app = on_deen()
        cls.client = cls.app.test_client()
        cls.key = rsa.generate_private_key(65537, 2048, default_backend())
        cls.other_key = rsa.generate_private_key(65537, 2048, default_backend())
        public = json.loads(RSAAlgorithm.to_jwk(cls.key.public_key()))
        cls.apple_keys = {"keys": [{**public, "kid": "apple-key", "alg": "RS256", "use": "sig"}]}
        with cls.app.app_context():
            db.create_all()
            SecurityCriticalTests._make_user(93002, role_type=2, email="apple-2@local.test")
            user_repo.add_user_by_social_id("apple-sub", "linked", "apple", 93002)
            SecurityCriticalTests._make_user(93003, role_type=3, email="apple-3@local.test")
            user_repo.add_user_by_social_id("apple-org-sub", "linked", "apple", 93003)
            SecurityCriticalTests._make_user(93012, role_type=2, email="apple-email-2@local.test")
            SecurityCriticalTests._make_user(93013, role_type=3, email="apple-email-3@local.test")

    def setUp(self):
        for patcher in (
            patch.dict(os.environ, {
                "APPLE_CLIENT_ID": "",
                "APPLE_CLIENT_IDS": "com.ondeen.user, com.app.ondeenorganizer",
            }),
            patch("app.services.customer.social.requests.get"),
        ):
            mocked = patcher.start()
            self.addCleanup(patcher.stop)
        mocked.return_value.json.return_value = self.apple_keys

    def _token(self, key=None, **changes):
        claims = {
            "iss": "https://appleid.apple.com", "aud": "com.ondeen.user",
            "sub": "apple-sub", "exp": int(time.time()) + 600, **changes,
        }
        return jwt.encode(claims, key or self.key, algorithm="RS256", headers={"kid": "apple-key"})

    def _login(self, token):
        return self.client.post(
            "/customer_app/users/register_social", json={"provider": "apple", "access_token": token}
        ).get_json()

    def test_valid_apple_token_signs_in(self):
        payload = self._login(self._token())
        self.assertTrue(payload["status"], payload)
        self.assertIn("access_token", payload["response"])

    def test_forged_apple_tokens_are_rejected(self):
        unsigned = jwt.encode({"sub": "apple-sub"}, None, algorithm="none", headers={"kid": "apple-key"})
        for token in (
            None, "apple-sub", "a.b.c", unsigned,
            self._token(key=self.other_key),
            self._token(aud="com.other.app"),
            self._token(iss="https://evil.example"),
            self._token(exp=int(time.time()) - 10),
        ):
            payload = self._login(token)
            self.assertIs(payload["status"], False, token)
            self.assertNotIn("access_token", json.dumps(payload))

    def test_apple_login_is_refused_until_the_client_id_is_configured(self):
        with patch.dict(os.environ, {"APPLE_CLIENT_ID": "", "APPLE_CLIENT_IDS": ""}):
            self.assertIs(self._login(self._token())["status"], False)

    def test_single_apple_client_id_still_works(self):
        with patch.dict(os.environ, {"APPLE_CLIENT_ID": "com.ondeen.user", "APPLE_CLIENT_IDS": ""}):
            self.assertTrue(self._login(self._token())["status"])

    def _organiser_login(self, token, **extra):
        with self.app.app_context():
            headers = {"auth-token": self.client.get("/generate_token").get_json()["access_token"]}
        return self.client.post(
            "/organizer_app/login/register_social",
            json={"provider": "apple", "access_token": token, **extra},
            headers=headers,
        ).get_json()

    def test_organiser_apple_token_signs_in(self):
        payload = self._organiser_login(self._token(aud="com.app.ondeenorganizer", sub="apple-org-sub"))
        self.assertTrue(payload["status"], payload)
        self.assertIn("access_token", payload["response"])

    def test_organiser_rejects_forged_apple_tokens(self):
        for token in (
            None, "apple-org-sub",
            self._token(key=self.other_key, sub="apple-org-sub"),
            self._token(aud="com.other.app", sub="apple-org-sub"),
        ):
            payload = self._organiser_login(token, sub="apple-org-sub", email="apple-3@local.test")
            self.assertIs(payload["status"], False, token)
            self.assertNotIn("access_token", json.dumps(payload))

    def test_verified_apple_email_links_the_existing_account(self):
        for login, email, sub in (
            (self._login, "apple-email-2@local.test", "new-apple-customer"),
            (self._organiser_login, "apple-email-3@local.test", "new-apple-organiser"),
        ):
            payload = login(self._token(sub=sub, email=email, email_verified="true"))
            self.assertTrue(payload["status"], payload)
            self.assertIn("access_token", payload["response"])
            with self.app.app_context():
                self.assertIsNotNone(user_repo.check_social_id(sub, "apple", 2 if login == self._login else 3))

    def test_unverified_apple_email_does_not_link_an_account(self):
        for login, email in (
            (self._login, "apple-email-2@local.test"),
            (self._organiser_login, "apple-email-3@local.test"),
        ):
            payload = login(self._token(sub="unverified-sub", email=email, email_verified=False))
            self.assertTrue(payload["status"], payload)
            self.assertIs(payload["response"]["is_register"], False)
            self.assertNotIn("access_token", payload["response"])

    def test_new_organiser_gets_the_name_the_app_sent(self):
        payload = self._organiser_login(
            self._token(sub="brand-new-apple", email="new@privaterelay.appleid.com", email_verified=True),
            first_name="Amina", last_name="Khan",
        )
        self.assertIs(payload["response"]["is_register"], False)
        self.assertEqual(payload["response"]["provider"], "apple")
        self.assertEqual(payload["response"]["first_name"], "Amina")
        self.assertEqual(payload["response"]["social_id"], "brand-new-apple")

    def test_new_apple_user_gets_a_registration_ticket_that_outlives_the_apple_token(self):
        payload = self._login(self._token(sub="ticket-sub", email="t@privaterelay.appleid.com", email_verified=True))
        ticket = payload["response"]["social_access_token"]
        with self.app.app_context(), patch("time.time", return_value=time.time() + 30 * 60):
            identity = SocialService.verify_registration_identity("apple", ticket, 2)
        self.assertEqual(identity["sub"], "ticket-sub")
        self.assertEqual(identity["provider"], "apple")

    def test_registration_ticket_is_bound_to_provider_role_and_expiry(self):
        identity = {"sub": "s", "provider": "apple", "email": None, "email_verified": False}
        ticket = SocialService.issue_registration_ticket(identity, 2)
        for provider, role in (("google", 2), ("apple", 3)):
            with self.assertRaises(ServiceError):
                SocialService.verify_registration_identity(provider, ticket, role)
        with patch("time.time", return_value=time.time() - 2 * 60 * 60):
            stale = SocialService.issue_registration_ticket(identity, 2)
        with self.assertRaisesRegex(ServiceError, "expired"):
            SocialService.verify_registration_identity("apple", stale, 2)

    def test_registration_ticket_and_login_token_are_not_interchangeable(self):
        ticket = SocialService.issue_registration_ticket(
            {"sub": "93002", "provider": "apple", "email": None, "email_verified": False}, 2)
        response = self.client.get("/customer_app/users/get_profile", headers={"Authorization": f"Bearer {ticket}"})
        self.assertNotEqual(response.status_code, 200)
        self.assertNotIn("apple-2@local.test", response.get_data(as_text=True))
        with self.app.app_context():
            login_token = user_repo.generate_token(Users.query.get(93002), 2)
        with self.assertRaises(ServiceError):
            SocialService.verify_registration_identity("apple", login_token, 2)

    def test_organiser_registration_cannot_link_a_claimed_apple_id(self):
        body = {"provider": "apple", "social_id": "victim-sub", "access_token": self._token(key=self.other_key)}
        with self.app.test_request_context(json=body), patch(
            "app.repositories.user.user.add_user_by_social_id"
        ) as link:
            result = OrganizerService.register(body, None)
            self.assertIn("Invalid Apple ID token", str(result))
            link.assert_not_called()

    def test_registration_cannot_link_a_claimed_apple_id(self):
        body = {"provider": "apple", "social_id": "victim-sub", "access_token": self._token(key=self.other_key)}
        with self.app.test_request_context(json=body), patch(
            "app.repositories.user.user.add_user_by_social_id"
        ) as link:
            result = CustomerService.register(body, None)
            self.assertIn("Invalid Apple ID token", str(result))
            link.assert_not_called()


class CorsOriginsTests(unittest.TestCase):
    def test_cors_is_not_wildcard(self):
        import wsgi

        origins = wsgi._cors_origins()
        self.assertNotIn("*", origins)
        response = wsgi.app.test_client().get(
            "/generate_token", headers={"Origin": "https://evil.example"}
        )
        self.assertNotEqual(response.headers.get("Access-Control-Allow-Origin"), "*")
        self.assertNotEqual(response.headers.get("Access-Control-Allow-Origin"), "https://evil.example")


if __name__ == "__main__":
    unittest.main()
