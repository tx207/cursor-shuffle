"""Steam authentication: the provider interface, the FakeAuth stub, the hook point.

M1–M4 use :class:`FakeAuthProvider`; M5 switches to the real Steam ticket.
Both are covered here, and the rule that matters most is asserted repeatedly:
**an unauthenticated build must report ``signed_out``, never a fabricated
session.**  Nothing in the client ever claims the user owns the app.
"""

from __future__ import annotations

import time
import unittest
from pathlib import Path

import pytest

try:  # pragma: no cover - environment probe
    import PySide6.QtWidgets  # noqa: F401
except ImportError as qt_error:  # pragma: no cover
    pytest.skip(f"Qt GUI stack unavailable: {qt_error}", allow_module_level=True)

from PySide6.QtWidgets import QApplication

from cursor_shuffle.ui.shop import config  # noqa: E402
from cursor_shuffle.ui.shop.steam_auth import (  # noqa: E402
    ERR_CANCELLED,
    ERR_NETWORK,
    ERR_STEAM_UNAVAILABLE,
    STATUS_FAILED,
    STATUS_OK,
    STATUS_PENDING,
    STATUS_SIGNED_OUT,
    AuthSession,
    AuthState,
    FakeAuthProvider,
    SteamAuthProvider,
    default_auth_provider,
)

APP: QApplication | None = None


def setUpModule() -> None:
    global APP
    APP = QApplication.instance() or QApplication([])


class AuthPayloadTests(unittest.TestCase):
    def test_signed_out_payload_shape(self) -> None:
        payload = AuthState().to_payload()
        self.assertEqual(payload, {"status": "signed_out", "session": None, "error": None})

    def test_ok_payload_carries_the_session(self) -> None:
        session = AuthSession(token="tok", steam_id="7656119", expires_at=1234.0, display_name="tx")
        payload = AuthState(status=STATUS_OK, session=session).to_payload()
        self.assertEqual(payload["status"], "ok")
        self.assertEqual(payload["session"]["token"], "tok")
        self.assertEqual(payload["session"]["steamId"], "7656119")

    def test_expired_session_is_detected_early(self) -> None:
        session = AuthSession(token="t", expires_at=1000.0)
        self.assertTrue(session.is_expired(now=1000.0))
        self.assertTrue(session.is_expired(now=980.0), "expiry is treated slightly early")
        self.assertFalse(session.is_expired(now=500.0))

    def test_session_without_expiry_never_expires(self) -> None:
        self.assertFalse(AuthSession(token="t").is_expired(now=9e9))


class FakeAuthProviderTests(unittest.TestCase):
    """The stub used for M1–M4 must never invent a signed-in user."""

    def setUp(self) -> None:
        self.auth = FakeAuthProvider()

    def test_default_state_is_signed_out_with_no_session(self) -> None:
        state = self.auth.state()
        self.assertEqual(state.status, STATUS_SIGNED_OUT)
        self.assertIsNone(state.session)

    def test_start_without_configuration_stays_signed_out(self) -> None:
        received: list[dict] = []
        self.auth.authChanged.connect(received.append)
        self.auth.start()
        self.assertEqual(received[-1]["status"], STATUS_SIGNED_OUT)
        self.assertIsNone(received[-1]["session"], "FakeAuth must not fabricate a session")
        self.assertEqual(received[-1]["error"], ERR_STEAM_UNAVAILABLE)

    def test_pending_is_emitted_before_the_result(self) -> None:
        received: list[dict] = []
        self.auth.authChanged.connect(received.append)
        self.auth.start()
        self.assertEqual(received[0]["status"], STATUS_PENDING)
        self.assertEqual(received[0]["session"], None)

    def test_a_configured_session_is_reported(self) -> None:
        auth = FakeAuthProvider(result_status=STATUS_OK, session=AuthSession(token="tok-xyz"))
        received: list[dict] = []
        auth.authChanged.connect(received.append)
        auth.start()
        self.assertEqual(received[-1]["status"], STATUS_OK)
        self.assertEqual(received[-1]["session"]["token"], "tok-xyz")

    def test_ok_without_a_session_does_not_claim_success(self) -> None:
        auth = FakeAuthProvider(result_status=STATUS_OK, session=None, error=ERR_STEAM_UNAVAILABLE)
        auth.start()
        self.assertNotEqual(auth.state().status, STATUS_OK)
        self.assertIsNone(auth.state().session)

    def test_sign_out_drops_the_token(self) -> None:
        auth = FakeAuthProvider(result_status=STATUS_OK, session=AuthSession(token="tok"))
        auth.start()
        auth.sign_out()
        self.assertEqual(auth.state().status, STATUS_SIGNED_OUT)
        self.assertIsNone(auth.state().session)

    def test_cancel_while_pending_reports_signed_out(self) -> None:
        received: list[dict] = []
        self.auth.authChanged.connect(received.append)
        self.auth.emit_pending_first = True
        self.auth._set_state(STATUS_PENDING, None, "")
        self.auth.cancel()
        self.assertEqual(received[-1]["status"], STATUS_SIGNED_OUT)
        self.assertEqual(received[-1]["error"], ERR_CANCELLED)

    def test_invalid_status_is_coerced_to_failed(self) -> None:
        self.auth._set_state("definitely-not-a-status", None, "")
        self.assertEqual(self.auth.state().status, STATUS_FAILED)

    def test_wrong_positional_argument_cannot_fake_a_signed_in_state(self) -> None:
        """A common mistake: passing the Qt parent positionally.

        ``FakeAuthProvider`` is a dataclass, so the first positional argument
        is ``result_status``.  ``FakeAuthProvider(some_widget)`` used to assign
        that widget to ``result_status``; it must now fall back to signed_out
        instead of producing a bogus state.
        """
        from PySide6.QtWidgets import QLabel

        widget = QLabel("not a status")
        auth = FakeAuthProvider(widget)
        self.assertEqual(auth.result_status, STATUS_SIGNED_OUT)
        self.assertIsNone(auth.session)
        auth.start()
        self.assertNotEqual(auth.state().status, STATUS_OK)
        self.assertIsNone(auth.state().session)

    def test_qt_parent_is_accepted_by_keyword_and_parent_method_survives(self) -> None:
        """The parent field must not shadow QObject.parent()."""
        from PySide6.QtWidgets import QLabel

        owner = QLabel("owner")
        auth = FakeAuthProvider(qt_parent=owner)
        self.assertIs(auth.parent(), owner, "QObject.parent() must still work")
        self.assertEqual(auth.result_status, STATUS_SIGNED_OUT)

    def test_start_calls_are_counted(self) -> None:
        self.auth.start()
        self.auth.start()
        self.assertEqual(self.auth.start_calls, 2)


class SteamAuthProviderTests(unittest.TestCase):
    """The real provider, with the Steam SDK call injected."""

    def _run(self, provider: SteamAuthProvider, timeout: float = 3.0) -> list[dict]:
        received: list[dict] = []
        provider.authChanged.connect(received.append)
        provider.start()
        deadline = time.time() + timeout
        while len(received) < 2 and time.time() < deadline:
            QApplication.processEvents()
            time.sleep(0.005)
        return received

    def test_reports_steam_unavailable_when_the_sdk_is_absent(self) -> None:
        provider = SteamAuthProvider()
        received = self._run(provider)
        self.assertEqual(received[-1]["status"], STATUS_FAILED)
        self.assertEqual(received[-1]["error"], ERR_STEAM_UNAVAILABLE)
        self.assertIsNone(received[-1]["session"],
                          "without Steam there must be no session at all")

    def test_ticket_is_exchanged_for_a_session(self) -> None:
        provider = SteamAuthProvider(
            ticket_fetcher=lambda identity, timeout: ("deadbeef", ""),
            ticket_exchanger=lambda ticket: (
                {"token": "tok-real", "steamId": "7656119", "expiresAt": time.time() + 900}, ""
            ),
        )
        received = self._run(provider)
        self.assertEqual(received[-1]["status"], STATUS_OK)
        self.assertEqual(received[-1]["session"]["token"], "tok-real")

    def test_pending_is_emitted_while_waiting(self) -> None:
        provider = SteamAuthProvider(
            ticket_fetcher=lambda identity, timeout: ("deadbeef", ""),
            ticket_exchanger=lambda ticket: ({"token": "tok"}, ""),
        )
        received = self._run(provider)
        self.assertEqual(received[0]["status"], STATUS_PENDING)

    def test_failed_ticket_reports_failure(self) -> None:
        provider = SteamAuthProvider(ticket_fetcher=lambda identity, timeout: (None, "ticket_failed"))
        received = self._run(provider)
        self.assertEqual(received[-1]["status"], STATUS_FAILED)
        self.assertIsNone(received[-1]["session"])

    def test_network_failure_is_reported(self) -> None:
        provider = SteamAuthProvider(
            ticket_fetcher=lambda identity, timeout: ("deadbeef", ""),
            ticket_exchanger=lambda ticket: (None, ERR_NETWORK),
        )
        received = self._run(provider)
        self.assertEqual(received[-1]["error"], ERR_NETWORK)

    def test_response_without_a_token_is_rejected(self) -> None:
        provider = SteamAuthProvider(
            ticket_fetcher=lambda identity, timeout: ("deadbeef", ""),
            ticket_exchanger=lambda ticket: ({"steamId": "7656"}, ""),
        )
        received = self._run(provider)
        self.assertEqual(received[-1]["status"], STATUS_FAILED)
        self.assertIsNone(received[-1]["session"])

    def test_ticket_is_fetched_with_the_configured_identity(self) -> None:
        seen: list[str] = []

        def fetcher(identity, timeout):
            seen.append(identity)
            return None, ERR_STEAM_UNAVAILABLE

        provider = SteamAuthProvider(ticket_fetcher=fetcher)
        self._run(provider)
        self.assertEqual(seen, [config.STEAM_TICKET_IDENTITY])
        self.assertEqual(config.STEAM_TICKET_IDENTITY, "cursorshuffle-shop")

    def test_default_provider_is_the_steam_one(self) -> None:
        self.assertIsInstance(default_auth_provider(), SteamAuthProvider)


class AuthSourcePolicyTests(unittest.TestCase):
    """Static guarantees the spec demands of the auth implementation."""

    def setUp(self) -> None:
        self.source = Path("cursor_shuffle/ui/shop/steam_auth.py").read_text(encoding="utf-8")

    def test_no_publisher_web_api_key_anywhere_in_the_client(self) -> None:
        lowered = self.source.lower()
        for forbidden in ("publisherkey", "publisher_key", "webapikey", "web_api_key"):
            self.assertNotIn(forbidden, lowered,
                             "the Steam Publisher Web API key must only ever live on the server")

    def test_ticket_is_cancelled_after_use(self) -> None:
        self.assertIn("_steamworks_cancel_ticket", self.source)
        self.assertIn("CancelAuthTicket", self.source)

    def test_token_is_never_written_to_disk(self) -> None:
        for forbidden in ("write_text", "json.dump(", "open(\"w", "open('w", "setValue("):
            self.assertNotIn(forbidden, self.source,
                             "the session token must stay in memory only")

    def test_ticket_exchange_is_https_only(self) -> None:
        self.assertIn("is_valid_https_url", self.source)

    def test_the_single_sdk_hook_point_is_documented(self) -> None:
        self.assertIn("GetAuthTicketForWebApi", self.source)
        self.assertIn("AuthenticateUserTicket", self.source)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
