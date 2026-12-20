"""Probe outcome classification.

Every outcome is classified: ok, rate_limited, server_error, overloaded,
timeout, auth_error, bad_request or network. test_provider_health.py covers
what each one does to availability.
"""

from monitor.probes.classify import classify_outcome


class TestClassifyOutcome:
    def test_ok_for_2xx(self) -> None:
        assert classify_outcome(status_code=200, error=None) == "ok"

    def test_rate_limited_for_429(self) -> None:
        assert classify_outcome(status_code=429, error=None) == "rate_limited"

    def test_server_error_for_5xx(self) -> None:
        assert classify_outcome(status_code=500, error=None) == "server_error"
        assert classify_outcome(status_code=502, error=None) == "server_error"
        assert classify_outcome(status_code=503, error=None) == "server_error"

    def test_overloaded_for_529(self) -> None:
        assert classify_outcome(status_code=529, error=None) == "overloaded"

    def test_auth_error_for_401_403(self) -> None:
        assert classify_outcome(status_code=401, error=None) == "auth_error"
        assert classify_outcome(status_code=403, error=None) == "auth_error"

    def test_bad_request_for_400(self) -> None:
        assert classify_outcome(status_code=400, error=None) == "bad_request"

    def test_timeout_from_exception(self) -> None:
        assert classify_outcome(status_code=None, error="timeout") == "timeout"

    def test_network_from_exception(self) -> None:
        assert classify_outcome(status_code=None, error="connection") == "network"

    def test_error_takes_precedence_over_status(self) -> None:
        # A timeout error with a status code should still classify as timeout
        assert classify_outcome(status_code=200, error="timeout") == "timeout"
