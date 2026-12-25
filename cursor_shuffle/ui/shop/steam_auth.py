"""Steam authentication for the Shop tab.

Contract (see the build spec, "ShopBridge và xác thực Steam"):

1. the app calls Steamworks ``GetAuthTicketForWebApi("cursorshuffle-shop")``
   and waits for ``GetTicketForWebApiResponse_t``;
2. Python POSTs the ticket, hex-encoded, to ``POST {API_BASE}/auth/steam``
   over HTTPS;
3. the server verifies it with ``AuthenticateUserTicket`` for the same identity
   and checks app ownership, then returns a short-lived token;
4. the app releases the ticket with ``CancelAuthTicket``; **the token lives in
   memory only** and is handed to Tab 1 through ``authChanged.session``;
5. when it expires, the page calls ``requestAuth()`` again.

No Steam Publisher Web API key ever appears in the client, and "owns the app"
is never asserted locally — the server is what actually enforces access, since
anything the client checks can be patched out.

Providers
---------
:class:`AuthProviderBase`
    Shared plumbing: the ``authChanged`` signal and state bookkeeping.
:class:`SteamAuthProvider`
    The real implementation.  The Steamworks call is isolated in
    :func:`_steamworks_get_ticket`, which is the single hook point for the Steam
    SDK (M5).  Until a Steamworks binding is present it reports "unavailable"
    rather than pretending to be signed in.
:class:`FakeAuthProvider`
    The stub used for milestones M1–M4 and by the test suite.  It never
    fabricates a purchase: by default it reports ``signed_out``, and it only
    produces a session when a test explicitly configures one.
"""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol

from PySide6.QtCore import QObject, Signal

from . import config, security

#: ``authChanged.status`` values.
STATUS_SIGNED_OUT = "signed_out"
STATUS_PENDING = "pending"
STATUS_OK = "ok"
STATUS_FAILED = "failed"

VALID_STATUSES = frozenset({STATUS_SIGNED_OUT, STATUS_PENDING, STATUS_OK, STATUS_FAILED})

#: Reasons surfaced in ``authChanged.error`` (stable identifiers, not prose).
ERR_STEAM_UNAVAILABLE = "steam_unavailable"
ERR_TICKET_TIMEOUT = "ticket_timeout"
ERR_TICKET_FAILED = "ticket_failed"
ERR_NETWORK = "network_error"
ERR_SERVER = "server_rejected"
ERR_BAD_RESPONSE = "bad_response"
ERR_CANCELLED = "cancelled"


@dataclass
class AuthSession:
    """A short-lived shop session.  Held in memory only — never written out."""

    token: str
    steam_id: str = ""
    expires_at: float = 0.0
    display_name: str = ""

    def is_expired(self, now: float) -> bool:
        """True when the token is (about to be) unusable."""
        if not self.expires_at:
            return False
        # Slightly early, so the page re-authenticates before it sees a 401.
        return now >= (self.expires_at - 30.0)

    def to_payload(self) -> dict[str, Any]:
        """What Tab 1 receives as ``authChanged.session``."""
        return {
            "token": self.token,
            "steamId": self.steam_id,
            "expiresAt": self.expires_at,
            "displayName": self.display_name,
        }


@dataclass
class AuthState:
    """Snapshot of the current authentication state."""

    status: str = STATUS_SIGNED_OUT
    session: AuthSession | None = None
    error: str = ""

    def to_payload(self) -> dict[str, Any]:
        """The ``authChanged`` payload: ``{status, session, error}``."""
        return {
            "status": self.status,
            "session": self.session.to_payload() if self.session else None,
            "error": self.error or None,
        }


class AuthProvider(Protocol):
    """What the Shop tab needs from an authentication backend."""

    def start(self) -> None:
        """Begin authenticating; the result arrives via ``authChanged``."""

    def sign_out(self) -> None:
        """Forget the in-memory session."""

    def state(self) -> AuthState:
        """Current state, for ``getAppState()``."""

    def cancel(self) -> None:
        """Abandon an in-flight attempt (used when the window closes)."""


class AuthProviderBase(QObject):
    """Shared plumbing: the ``authChanged`` signal and state bookkeeping."""

    #: Emitted with ``{status, session, error}``.
    authChanged = Signal("QVariant")

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._state = AuthState()

    def state(self) -> AuthState:
        return self._state

    def _set_state(self, status: str, session: AuthSession | None = None, error: str = "") -> None:
        if status not in VALID_STATUSES:
            status = STATUS_FAILED
        self._state = AuthState(status=status, session=session, error=error)
        self.authChanged.emit(self._state.to_payload())

    def sign_out(self) -> None:
        # The token is dropped, never persisted anywhere.
        self._set_state(STATUS_SIGNED_OUT, None, "")

    def cancel(self) -> None:  # pragma: no cover - overridden where meaningful
        return None


# ---------------------------------------------------------------------------
# Stub used until M5, and by every test before it
# ---------------------------------------------------------------------------
@dataclass
class FakeAuthProvider(AuthProviderBase):
    """Deterministic stand-in for Steam auth (M1–M4, and the test suite).

    It deliberately does **not** fake a successful purchase or a signed-in
    user: with no configuration it reports ``signed_out`` with
    ``steam_unavailable``, which is the honest state of a build without
    Steamworks.  A test that wants a session must say so explicitly.

    ``result_status``/``session``/``error`` describe what the next
    :meth:`start` will produce; calls are counted in :attr:`start_calls`.
    """

    result_status: str = STATUS_SIGNED_OUT
    session: AuthSession | None = None
    error: str = ERR_STEAM_UNAVAILABLE
    start_calls: int = field(default=0, init=False)
    emit_pending_first: bool = True
    #: Qt parent.  Must be passed by keyword: this is a dataclass, so the
    #: first *positional* argument is ``result_status``, not the parent.
    #: Named ``qt_parent`` and not ``parent`` on purpose — a dataclass field
    #: called ``parent`` would shadow ``QObject.parent()``, which Qt itself
    #: and PySide6 internals call.
    qt_parent: QObject | None = None

    def __post_init__(self) -> None:
        # A dataclass does not call the base __init__, so both the QObject and
        # the AuthProviderBase state bookkeeping have to be initialised here.
        AuthProviderBase.__init__(self, self.qt_parent)
        # Guard against a wrong argument order reaching us: anything that is not
        # a real status is reset to signed_out rather than being taken as one,
        # so a mistake here can never produce a bogus signed-in state.
        if self.result_status not in VALID_STATUSES:
            self.result_status = STATUS_SIGNED_OUT
            self.session = None

    def start(self) -> None:
        self.start_calls += 1
        if self.emit_pending_first:
            self._set_state(STATUS_PENDING, None, "")
        if self.result_status == STATUS_OK and self.session is not None:
            self._set_state(STATUS_OK, self.session, "")
        elif self.result_status == STATUS_OK:
            # Never report "ok" without a session: that would be a signed-in
            # state with nothing behind it, which the spec forbids outright.
            self._set_state(STATUS_FAILED, None, self.error or ERR_STEAM_UNAVAILABLE)
        else:
            self._set_state(self.result_status, None, self.error or "")

    def cancel(self) -> None:
        if self._state.status == STATUS_PENDING:
            self._set_state(STATUS_SIGNED_OUT, None, ERR_CANCELLED)


# ---------------------------------------------------------------------------
# Real provider (Steam SDK hook point — M5)
# ---------------------------------------------------------------------------
def _steamworks_get_ticket(identity: str, timeout: float) -> tuple[str | None, str]:
    """Obtain a Steam Web API auth ticket.

    **This is the single Steam SDK hook point.**  It must call
    ``ISteamUser::GetAuthTicketForWebApi(identity)``, wait for
    ``GetTicketForWebApiResponse_t`` on the Steam callback queue and return the
    ticket as a hex string.  It returns ``(None, reason)`` when Steam is not
    running or no Steamworks binding is present, which is the case in the
    public GitHub build and on any machine without Steam.
    """
    try:  # pragma: no cover - only reachable in a Steam build with the SDK
        import steamworks  # type: ignore  # noqa: F401
    except ImportError:
        return None, ERR_STEAM_UNAVAILABLE
    # A binding exists but is not wired up in this source tree.  Refusing is
    # correct: silently reporting a session would fake app ownership.
    return None, ERR_STEAM_UNAVAILABLE


def _steamworks_cancel_ticket(handle: int) -> None:  # pragma: no cover - SDK only
    """Release a ticket with ``CancelAuthTicket`` once it has been exchanged."""
    return None


def _post_ticket_to_api(ticket_hex: str) -> tuple[dict[str, Any] | None, str]:
    """``POST {API_BASE}/auth/steam`` with the hex ticket, over HTTPS.

    Returns ``(payload, "")`` or ``(None, error_code)``.  Neither the ticket nor
    the resulting token is ever logged.
    """
    from PySide6.QtCore import QByteArray, QUrl
    from PySide6.QtNetwork import QNetworkAccessManager, QNetworkRequest

    url = config.auth_steam_url()
    if not security.is_valid_https_url(url) and not security.is_dev_http_url(url):
        return None, ERR_SERVER
    manager = QNetworkAccessManager()
    request = QNetworkRequest(QUrl(url))
    request.setHeader(QNetworkRequest.KnownHeaders.ContentTypeHeader, "application/json")
    request.setTransferTimeout(int(config.API_TIMEOUT_SECONDS * 1000))
    body = json.dumps({"ticket": ticket_hex, "identity": config.STEAM_TICKET_IDENTITY}).encode("utf-8")
    reply = manager.post(request, QByteArray(body))
    finished = threading.Event()
    reply.finished.connect(finished.set)
    if not finished.wait(config.API_TIMEOUT_SECONDS):  # pragma: no cover - timing
        reply.abort()
        return None, ERR_NETWORK
    status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
    raw = bytes(reply.readAll())
    reply.deleteLater()
    manager.deleteLater()
    if status != 200:
        return None, ERR_SERVER
    if len(raw) > config.MAX_API_RESPONSE_BYTES:
        return None, ERR_BAD_RESPONSE
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None, ERR_BAD_RESPONSE
    if not isinstance(payload, dict) or not isinstance(payload.get("token"), str):
        return None, ERR_BAD_RESPONSE
    return payload, ""


class SteamAuthProvider(AuthProviderBase):
    """Real Steam ticket exchange.  Runs off the UI thread, never blocks it."""

    def __init__(
        self,
        parent: QObject | None = None,
        *,
        ticket_fetcher: Callable[[str, float], tuple[str | None, str]] | None = None,
        ticket_exchanger: Callable[[str], tuple[dict[str, Any] | None, str]] | None = None,
    ) -> None:
        super().__init__(parent)
        # Injectable so M5 can be tested without a running Steam client.
        self._ticket_fetcher = ticket_fetcher or _steamworks_get_ticket
        self._ticket_exchanger = ticket_exchanger or _post_ticket_to_api
        self._worker: threading.Thread | None = None
        self._cancelled = False

    def start(self) -> None:
        if self._worker is not None and self._worker.is_alive():
            return
        self._cancelled = False
        self._set_state(STATUS_PENDING, None, "")
        self._worker = threading.Thread(target=self._run, name="shop-steam-auth", daemon=True)
        self._worker.start()

    def _run(self) -> None:
        ticket, error = self._ticket_fetcher(config.STEAM_TICKET_IDENTITY, config.AUTH_TICKET_TIMEOUT_SECONDS)
        if self._cancelled:
            return
        if not ticket:
            self._publish(STATUS_FAILED, None, error or ERR_TICKET_FAILED)
            return
        try:
            payload, exchange_error = self._ticket_exchanger(ticket)
        finally:
            # The ticket is single-use; release it whatever happened.
            _steamworks_cancel_ticket(0)
        if self._cancelled:
            return
        if not payload:
            self._publish(STATUS_FAILED, None, exchange_error or ERR_NETWORK)
            return
        session = AuthSession(
            token=str(payload.get("token", "")),
            steam_id=str(payload.get("steamId", "") or ""),
            expires_at=float(payload.get("expiresAt", 0) or 0),
            display_name=str(payload.get("displayName", "") or ""),
        )
        if not session.token:
            self._publish(STATUS_FAILED, None, ERR_BAD_RESPONSE)
            return
        self._publish(STATUS_OK, session, "")

    def _publish(self, status: str, session: AuthSession | None, error: str) -> None:
        # Emitting from the worker thread is safe: a receiver connected across
        # threads is invoked on its own thread by the Qt event loop.
        self._set_state(status, session, error)

    def cancel(self) -> None:
        self._cancelled = True


def default_auth_provider(parent: QObject | None = None) -> AuthProviderBase:
    """The provider this build should use.

    Returns :class:`SteamAuthProvider`; it reports ``steam_unavailable`` when
    Steam is not running, which is what makes Tab 1 show the intro page with a
    Retry button rather than a fake signed-in state.
    """
    return SteamAuthProvider(parent)


__all__ = [
    "ERR_BAD_RESPONSE",
    "ERR_CANCELLED",
    "ERR_NETWORK",
    "ERR_SERVER",
    "ERR_STEAM_UNAVAILABLE",
    "ERR_TICKET_FAILED",
    "ERR_TICKET_TIMEOUT",
    "STATUS_FAILED",
    "STATUS_OK",
    "STATUS_PENDING",
    "STATUS_SIGNED_OUT",
    "VALID_STATUSES",
    "AuthProvider",
    "AuthProviderBase",
    "AuthSession",
    "AuthState",
    "FakeAuthProvider",
    "SteamAuthProvider",
    "default_auth_provider",
]
