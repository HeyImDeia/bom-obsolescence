"""Small Nexar Supply HTTP client used by W4's alternative discovery.

Nexar is the second cross-reference source alongside W3's DigiKey client. This
module owns authentication and transport only: it returns raw payloads and
leaves every interpretation to ``bom_scaffold.alternatives``. Standard library
only, and credentials never appear in raised error messages.

The client-credentials access token is held in memory for the lifetime of the
client and is never written to disk or stored with the cached responses.
"""
from __future__ import annotations

import json
import os
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .w4_env import W4EnvironmentError, load_w4_environment


IDENTITY_URL = "https://identity.nexar.com/connect/token"
GRAPHQL_URL = "https://api.nexar.com/graphql/"
DEFAULT_SCOPE = "supply.domain"
DEFAULT_COUNTRY = "US"
DEFAULT_CURRENCY = "USD"

# How many matches of the *original* MPN one request may pull. The part
# allowance counts returned parts, and the evaluation app's allowance is a
# lifetime one, so this is a single exact match unless a caller insists.
DEFAULT_MATCH_LIMIT = 1
MAX_MATCH_LIMIT = 10

# Live calls are opt-in. The evaluation app has a lifetime part allowance, so
# Nexar is a one-shot recording rather than a runtime source: nothing reaches
# the network unless this flag is deliberately set for that one run.
LIVE_FLAG = "NEXAR_LIVE_CALLS"
_ENABLED_VALUES = {"1", "true", "yes", "on"}

# Refresh a little before the server-side expiry so a long call cannot start
# with a token that dies mid-flight.
_TOKEN_EXPIRY_MARGIN_SECONDS = 60.0
_MAX_UPSTREAM_MESSAGE = 200

# Field names checked against the live schema by introspection on 2026-09-17:
# Query.supMultiMatch(queries: [SupPartMatchQuery]) -> [SupPartMatch],
# SupPartMatch{reference, hits, parts, error}, SupPart.similarParts,
# SupPart.specs -> SupSpec{attribute, displayValue, value, units, siValue},
# SupPart.sellers -> SupPartSeller{company, isAuthorized, offers}.
# SupPart.similarParts takes no arguments, so how many candidates come back is
# Nexar's decision and cannot be capped in the query. Only the match limit
# below is ours to bound; trimming the candidates is the merge stage's job.
# Lifecycle is only reachable through SupPart.extras, which the schema marks
# "for internal use only", so W4 does not request it: lifecycle stays W3's
# DigiKey evidence, plus whatever a category exposes as an ordinary spec.
_PART_FRAGMENT = """
fragment W4PartFields on SupPart {
  id
  mpn
  name
  shortDescription
  akaMpns
  octopartUrl
  manufacturer { id name }
  category { id name path }
  specs { attribute { name shortname group } displayValue value units siValue }
  totalAvail
  estimatedFactoryLeadDays
  sellers {
    company { name }
    isAuthorized
    isBroker
    offers { sku inventoryLevel moq packaging clickUrl updated }
  }
}
"""

SIMILAR_PARTS_QUERY = (
    _PART_FRAGMENT
    + """
query W4SimilarParts(
  $mpn: String!
  $manufacturer: String
  $limit: Int!
  $country: String!
  $currency: String!
) {
  supMultiMatch(
    queries: [{mpn: $mpn, manufacturer: $manufacturer, limit: $limit, reference: "w4-original"}]
    country: $country
    currency: $currency
  ) {
    reference
    hits
    error
    parts {
      ...W4PartFields
      similarParts { ...W4PartFields }
    }
  }
}
"""
)


class NexarError(Exception):
    """A safe-to-report Nexar failure with a stable issue code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class NexarNoRecord(NexarError):
    """The request succeeded semantically, but Nexar has no such record."""


class NexarLiveCallsDisabled(NexarError):
    """A call was attempted while live Nexar access is switched off."""


def live_calls_enabled() -> bool:
    """True when the operator has opted in to spending Nexar part allowance.

    Read at request time rather than at construction, so no object built
    earlier can carry permission the environment no longer grants.
    """
    return os.getenv(LIVE_FLAG, "").strip().casefold() in _ENABLED_VALUES


class NexarClient:
    """Call the Nexar Supply GraphQL API with environment credentials."""

    def __init__(
        self,
        *,
        client_id: str,
        client_secret: str,
        scope: str = DEFAULT_SCOPE,
        timeout_seconds: float = 15.0,
        country: str = DEFAULT_COUNTRY,
        currency: str = DEFAULT_CURRENCY,
        identity_url: str = IDENTITY_URL,
        graphql_url: str = GRAPHQL_URL,
    ) -> None:
        self._client_id = client_id
        self._client_secret = client_secret
        self.scope = scope
        self.timeout_seconds = timeout_seconds
        self.country = country
        self.currency = currency
        self.identity_url = identity_url
        self.graphql_url = graphql_url
        self._access_token: str | None = None
        self._expires_at = 0.0

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<NexarClient graphql_url={self.graphql_url!r}>"

    @classmethod
    def from_environment(cls) -> "NexarClient":
        try:
            load_w4_environment()
        except W4EnvironmentError as exc:
            raise NexarError("nexar_configuration_invalid", str(exc)) from exc

        client_id = os.getenv("NEXAR_CLIENT_ID", "").strip()
        client_secret = os.getenv("NEXAR_CLIENT_SECRET", "").strip()
        if not client_id or not client_secret:
            raise NexarError(
                "nexar_configuration_missing",
                "NEXAR_CLIENT_ID and NEXAR_CLIENT_SECRET are not configured.",
            )

        timeout_text = os.getenv("NEXAR_TIMEOUT_SECONDS", "15").strip()
        try:
            timeout_seconds = float(timeout_text)
        except ValueError as exc:
            raise NexarError(
                "nexar_configuration_invalid",
                "NEXAR_TIMEOUT_SECONDS must be a number.",
            ) from exc
        if timeout_seconds <= 0:
            raise NexarError(
                "nexar_configuration_invalid",
                "NEXAR_TIMEOUT_SECONDS must be greater than zero.",
            )

        return cls(
            client_id=client_id,
            client_secret=client_secret,
            scope=os.getenv("NEXAR_SCOPE", "").strip() or DEFAULT_SCOPE,
            timeout_seconds=timeout_seconds,
        )

    def similar_parts(
        self,
        mpn: str,
        manufacturer: str | None = None,
        limit: int = DEFAULT_MATCH_LIMIT,
    ) -> dict[str, Any]:
        """Return Nexar's raw payload for one MPN, with its similar parts.

        One MPN per request, never a whole BOM. ``limit`` bounds how many
        matches of the *original* Nexar may return, because returned parts are
        what the account's part allowance counts; capping, de-duplicating and
        ranking the candidates belong to the merge stage.

        The payload keeps Nexar's own shape:
        ``{"data": {"supMultiMatch": [{"hits", "parts": [{..., "similarParts": [...]}]}]}}``.

        Raises ``NexarNoRecord`` when Nexar knows no such part, which is an
        empty search rather than a failed one.
        """
        exact_mpn = (mpn or "").strip()
        if not exact_mpn:
            raise NexarError(
                "nexar_request_invalid",
                "An exact manufacturer part number is required.",
            )
        variables = {
            "mpn": exact_mpn,
            "manufacturer": (manufacturer or "").strip() or None,
            "limit": max(1, min(int(limit), MAX_MATCH_LIMIT)),
            "country": self.country,
            "currency": self.currency,
        }
        payload = self.graphql(SIMILAR_PARTS_QUERY, variables)

        matches = payload["data"].get("supMultiMatch")
        first = matches[0] if isinstance(matches, list) and matches else None
        if not isinstance(first, dict):
            raise NexarError(
                "nexar_response_invalid",
                "Nexar returned no match block for the query.",
            )
        if not first.get("parts"):
            error = first.get("error")
            if isinstance(error, str) and error.strip():
                raise NexarError(
                    "nexar_response_invalid",
                    f"Nexar reported a match error: {_short(error)}",
                )
            raise NexarNoRecord(
                "nexar_no_record",
                "Nexar has no part matching that manufacturer part number.",
            )
        return payload

    def graphql(
        self, query: str, variables: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """POST one GraphQL document and return the decoded response body."""
        body = json.dumps({"query": query, "variables": variables or {}}).encode(
            "utf-8"
        )
        payload = self._request_json(
            self.graphql_url,
            body=body,
            content_type="application/json",
            token=self._token(),
        )
        errors = payload.get("errors")
        if errors:
            raise _graphql_error(errors)
        if not isinstance(payload.get("data"), dict):
            raise NexarError(
                "nexar_response_invalid",
                "Nexar returned a response without a data object.",
            )
        return payload

    def _token(self) -> str:
        if (
            self._access_token
            and time.monotonic() < self._expires_at - _TOKEN_EXPIRY_MARGIN_SECONDS
        ):
            return self._access_token

        body = urlencode(
            {
                "grant_type": "client_credentials",
                "client_id": self._client_id,
                "client_secret": self._client_secret,
                "scope": self.scope,
            }
        ).encode("ascii")
        payload = self._request_json(
            self.identity_url,
            body=body,
            content_type="application/x-www-form-urlencoded",
            is_token_request=True,
        )
        token = payload.get("access_token")
        expires_in = payload.get("expires_in", 600)
        if not isinstance(token, str) or not token:
            raise NexarError(
                "nexar_response_invalid",
                "Nexar's token response did not include an access token.",
            )
        if not isinstance(expires_in, (int, float)) or expires_in <= 0:
            expires_in = 600
        self._access_token = token
        self._expires_at = time.monotonic() + float(expires_in)
        return token

    def _request_json(
        self,
        url: str,
        *,
        body: bytes,
        content_type: str,
        token: str | None = None,
        is_token_request: bool = False,
    ) -> dict[str, Any]:
        if not live_calls_enabled():
            raise NexarLiveCallsDisabled(
                "nexar_live_disabled",
                "Live Nexar calls are switched off. The evaluation app's part "
                f"allowance is a lifetime one, so set {LIVE_FLAG}=true only for "
                "the single run that is meant to spend it.",
            )

        headers = {"Accept": "application/json", "Content-Type": content_type}
        if token:
            headers["Authorization"] = f"Bearer {token}"

        request = Request(url, data=body, headers=headers)
        try:
            with urlopen(request, timeout=self.timeout_seconds) as response:
                raw = response.read()
        except HTTPError as exc:
            raise _http_error(exc, is_token_request=is_token_request) from exc
        except (URLError, TimeoutError, OSError) as exc:
            raise NexarError(
                "nexar_unavailable",
                "The Nexar service could not be reached.",
            ) from exc

        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise NexarError(
                "nexar_response_invalid",
                "Nexar returned an invalid JSON response.",
            ) from exc
        if not isinstance(payload, dict):
            raise NexarError(
                "nexar_response_invalid",
                "Nexar returned an unexpected response shape.",
            )
        return payload


def _http_error(exc: HTTPError, *, is_token_request: bool) -> NexarError:
    """Map an HTTP status to a stable code. Never echoes the request body."""
    if exc.code in {401, 403} or (is_token_request and exc.code == 400):
        return NexarError(
            "nexar_authentication_failed",
            "Nexar rejected the configured credentials or API access.",
        )
    if exc.code == 429:
        return NexarError("nexar_rate_limited", "Nexar's request limit was reached.")
    if exc.code >= 500:
        return NexarError("nexar_unavailable", "Nexar is temporarily unavailable.")
    return NexarError(
        "nexar_request_failed",
        f"Nexar rejected the request with HTTP {exc.code}.",
    )


def _graphql_error(errors: Any) -> NexarError:
    """Classify GraphQL errors, which arrive with HTTP 200."""
    messages: list[str] = []
    if isinstance(errors, list):
        for item in errors:
            if not isinstance(item, dict):
                continue
            message = item.get("message")
            if isinstance(message, str):
                messages.append(message)
            extensions = item.get("extensions")
            if isinstance(extensions, dict):
                code = extensions.get("code")
                if isinstance(code, str):
                    messages.append(code)
    haystack = " ".join(messages).casefold()

    # Rate limiting first: "rate limit exceeded" is throttling, not the part
    # allowance, and the two need different handling upstream.
    if (
        "rate limit" in haystack
        or "too many requests" in haystack
        or "throttl" in haystack
    ):
        return NexarError("nexar_rate_limited", "Nexar's request limit was reached.")
    if (
        "quota" in haystack
        or "allowance" in haystack
        or "exceeded" in haystack
        or "monthly limit" in haystack
    ):
        return NexarError(
            "nexar_quota_exceeded",
            "Nexar refused the request against the account's part allowance"
            f"{_first_message(messages)}",
        )
    if (
        "unauthorized" in haystack
        or "unauthenticated" in haystack
        or "forbidden" in haystack
        or "permission" in haystack
        or "access denied" in haystack
    ):
        return NexarError(
            "nexar_authentication_failed",
            "Nexar rejected the configured credentials or API access.",
        )
    return NexarError(
        "nexar_response_invalid",
        f"Nexar returned a GraphQL error{_first_message(messages)}",
    )


def _first_message(messages: list[str]) -> str:
    """A short upstream hint. GraphQL messages describe the query, not secrets."""
    if not messages:
        return "."
    return f": {_short(messages[0])}"


def _short(text: str) -> str:
    collapsed = " ".join(text.split())
    if len(collapsed) > _MAX_UPSTREAM_MESSAGE:
        return collapsed[:_MAX_UPSTREAM_MESSAGE] + "..."
    return collapsed
