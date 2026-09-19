"""The one DigiKey HTTP client, shared by lifecycle lookup and alternative finding.

The client keeps authentication and transport details out of lifecycle policy.
It uses only the Python standard library and never includes credentials in
raised error messages.

Two callers share it. Lifecycle lookup (W3) needs ProductDetails, the keyword
search that resolves a duplicate part number to one manufacturer, and the
ChangeNotifications endpoint behind the stored user login. Alternative finding
(W4) needs Substitutions, the same keyword search narrowed by parametric
filters, and the filter options a category offers. Paths, request bodies and
response field names for the W4 additions come from DigiKey's Product
Information V4 swagger ("ProductSearch Api" v4, host api.digikey.com, basePath
/products/v4), downloaded 2026-09-18 from developer.digikey.com.
"""
from __future__ import annotations

import json
import os
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from .digikey_tokens import DEFAULT_TOKEN_FILE, DigiKeyTokenStore, TokenStoreError


_DEFAULT_ENV_FILE = Path.home() / ".bom-obsolescence.env"
_DIGIKEY_ENV_KEYS = {
    "DIGIKEY_ACCOUNT_ID",
    "DIGIKEY_CLIENT_ID",
    "DIGIKEY_CLIENT_SECRET",
    "DIGIKEY_CURRENCY",
    "DIGIKEY_LANGUAGE",
    "DIGIKEY_SANDBOX",
    "DIGIKEY_SITE",
    "DIGIKEY_THREE_LEGGED_ACCESS_TOKEN",
    "DIGIKEY_TIMEOUT_SECONDS",
    "DIGIKEY_TOKEN_FILE",
}


class DigiKeyError(Exception):
    """A safe-to-report DigiKey failure with a stable issue code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class DigiKeyNoRecord(DigiKeyError):
    """The request succeeded semantically, but DigiKey has no such record."""


class DigiKeyDuplicateProducts(DigiKeyError):
    """Several manufacturers sell this part number; a manufacturer ID is needed."""


class DigiKeyClient:
    """Call the DigiKey Product Information APIs with environment credentials."""

    def __init__(
        self,
        *,
        client_id: str,
        client_secret: str | None,
        account_id: str | None,
        three_legged_access_token: str | None,
        sandbox: bool,
        site: str,
        language: str,
        currency: str,
        timeout_seconds: float,
        token_store: DigiKeyTokenStore | None = None,
    ) -> None:
        self.client_id = client_id
        self.client_secret = client_secret
        self.account_id = account_id
        self._three_legged_access_token = three_legged_access_token
        self.token_store = token_store
        self.site = site
        self.language = language
        self.currency = currency
        self.timeout_seconds = timeout_seconds
        host = "sandbox-api.digikey.com" if sandbox else "api.digikey.com"
        self.base_url = f"https://{host}"
        self._two_legged_access_token: str | None = None
        self._two_legged_expires_at = 0.0
        # Change-notice answers (the endpoint allows only 50 calls), kept per
        # process: a part's lookup and its research share one call. Failures
        # are not kept, so a later call can retry.
        self._pcn_cache: dict[str, dict[str, Any] | DigiKeyNoRecord] = {}

    @classmethod
    def from_environment(cls) -> "DigiKeyClient":
        _load_environment_file()
        client_id = os.getenv("DIGIKEY_CLIENT_ID", "").strip()
        client_secret = os.getenv("DIGIKEY_CLIENT_SECRET", "").strip() or None
        account_id = os.getenv("DIGIKEY_ACCOUNT_ID", "").strip() or None
        three_legged_token = (
            os.getenv("DIGIKEY_THREE_LEGGED_ACCESS_TOKEN", "").strip() or None
        )

        if not client_id:
            raise DigiKeyError(
                "digikey_configuration_missing",
                "DIGIKEY_CLIENT_ID is not configured.",
            )
        # Product lookups always use the app login; a user token only adds PCNs.
        if not client_secret:
            raise DigiKeyError(
                "digikey_configuration_missing",
                "DIGIKEY_CLIENT_SECRET is required for ProductDetails calls.",
            )
        if not account_id:
            raise DigiKeyError(
                "digikey_configuration_missing",
                "DIGIKEY_ACCOUNT_ID is required for two-legged ProductDetails calls.",
            )

        timeout_text = os.getenv("DIGIKEY_TIMEOUT_SECONDS", "15").strip()
        try:
            timeout_seconds = float(timeout_text)
        except ValueError as exc:
            raise DigiKeyError(
                "digikey_configuration_invalid",
                "DIGIKEY_TIMEOUT_SECONDS must be a number.",
            ) from exc
        if timeout_seconds <= 0:
            raise DigiKeyError(
                "digikey_configuration_invalid",
                "DIGIKEY_TIMEOUT_SECONDS must be greater than zero.",
            )

        token_store = None
        if not three_legged_token:
            token_path = os.getenv("DIGIKEY_TOKEN_FILE", "").strip()
            try:
                token_store = DigiKeyTokenStore(
                    Path(token_path) if token_path else DEFAULT_TOKEN_FILE
                )
            except TokenStoreError as exc:
                raise DigiKeyError(exc.code, str(exc)) from exc

        return cls(
            client_id=client_id,
            client_secret=client_secret,
            account_id=account_id,
            three_legged_access_token=three_legged_token,
            sandbox=os.getenv("DIGIKEY_SANDBOX", "").strip().casefold()
            in {"1", "true", "yes"},
            site=os.getenv("DIGIKEY_SITE", "US").strip() or "US",
            language=os.getenv("DIGIKEY_LANGUAGE", "en").strip() or "en",
            currency=os.getenv("DIGIKEY_CURRENCY", "USD").strip() or "USD",
            timeout_seconds=timeout_seconds,
            token_store=token_store,
        )

    @property
    def can_fetch_pcns(self) -> bool:
        """PCNs require a user-authorized, three-legged login."""
        return self._three_legged_access_token is not None or (
            self.token_store is not None and self.token_store.exists()
        )

    def product_details(
        self, product_number: str, manufacturer_id: int | None = None,
    ) -> dict[str, Any]:
        path_number = quote(product_number, safe="")
        url = f"{self.base_url}/products/v4/search/{path_number}/productdetails"
        if manufacturer_id is not None:
            url += "?" + urlencode({"manufacturerId": manufacturer_id})
        # Never the user token: an expired PCN login must not break lookups.
        return self._request_json(url, token=self._two_legged_token())

    def keyword_search(
        self,
        keywords: str,
        *,
        limit: int = 50,
        offset: int = 0,
        category_id: int | str | None = None,
        manufacturer_ids: Sequence[int | str] = (),
        parametric_filters: Mapping[int | str, Sequence[int | str]] | None = None,
        search_options: Sequence[str] = (),
        minimum_quantity_available: int | None = None,
        includes: str | None = None,
    ) -> dict[str, Any]:
        """Search by keyword, optionally narrowed by parametric filters.

        Called bare -- ``keyword_search(mpn)`` -- this is the lifecycle lookup's
        search for the manufacturers of a duplicate MPN, and asks for the widest
        page the swagger allows.

        Product Information V4: ``POST /products/v4/search/keyword`` with a
        ``KeywordRequest`` body, answering ``KeywordResponse`` with ``Products``,
        ``ExactMatches``, ``ProductsCount`` and ``FilterOptions``.

        ``parametric_filters`` maps a DigiKey ``ParameterId`` to the ``ValueId``
        values selected for it, exactly as ``FilterOptions.ParametricFilters``
        publishes them, so no identifier here is invented by the caller.
        ``search_options`` takes the swagger's enum (``InStock``,
        ``NormallyStocking``, ``HasDatasheet``, ``RohsCompliant`` and so on).
        """
        request: dict[str, Any] = {
            "Keywords": keywords,
            # The swagger allows 1 to 50 products per request.
            "Limit": max(1, min(int(limit), 50)),
            "Offset": max(0, int(offset)),
        }

        filters: dict[str, Any] = {}
        if category_id is not None:
            filters["CategoryFilter"] = [{"Id": str(category_id)}]
        if manufacturer_ids:
            filters["ManufacturerFilter"] = [
                {"Id": str(identifier)} for identifier in manufacturer_ids
            ]
        if search_options:
            filters["SearchOptions"] = list(search_options)
        if minimum_quantity_available is not None:
            filters["MinimumQuantityAvailable"] = int(minimum_quantity_available)

        selected = [
            {
                "ParameterId": int(parameter_id),
                "FilterValues": [{"Id": str(value)} for value in values],
            }
            for parameter_id, values in (parametric_filters or {}).items()
            if values
        ]
        if selected:
            parameter_request: dict[str, Any] = {"ParameterFilters": selected}
            if category_id is not None:
                parameter_request["CategoryFilter"] = {"Id": str(category_id)}
            filters["ParameterFilterRequest"] = parameter_request

        if filters:
            request["FilterOptionsRequest"] = filters

        url = _with_query(
            f"{self.base_url}/products/v4/search/keyword", {"includes": includes}
        )
        # Never the user token: an expired PCN login must not break searches.
        return self._request_json(
            url,
            token=self._two_legged_token(),
            body=json.dumps(request).encode("utf-8"),
            content_type="application/json",
        )

    def substitutions(
        self, product_number: str, *, includes: str | None = None
    ) -> dict[str, Any]:
        """Retrieve the substitutes DigiKey lists for a product.

        Product Information V4: ``GET /products/v4/search/{productNumber}/substitutions``,
        answering ``ProductSubstitutesResponse`` with ``ProductSubstitutesCount``
        and ``ProductSubstitutes``. Each substitute carries ``SubstituteType``,
        ``ManufacturerProductNumber``, ``Manufacturer``, ``DigiKeyProductNumber``,
        ``QuantityAvailable``, ``ProductUrl`` and ``Description``.

        A bare manufacturer part number works as well as a DigiKey product
        number, so no ProductDetails lookup is needed first: production answered
        ``GRM1885C1H330GA01D`` with 52 substitutes directly. Part numbers
        containing a slash, such as ``MCP23S17-E/SS``, are encoded for the path.
        """
        path_number = quote(product_number, safe="")
        url = f"{self.base_url}/products/v4/search/{path_number}/substitutions"
        return self._request_json(
            _with_query(url, {"includes": includes}),
            token=self._two_legged_token(),
        )

    def category_filter_options(
        self,
        keywords: str,
        *,
        category_id: int | str | None = None,
        limit: int = 1,
    ) -> dict[str, Any]:
        """Return the filter options DigiKey offers for a category.

        Product Information V4 publishes no standalone filter-options endpoint:
        the options arrive inside ``KeywordResponse.FilterOptions``, so this
        runs the smallest keyword search that still carries them. Read
        ``FilterOptions.ParametricFilters`` for each filter's ``ParameterId``,
        ``ParameterName`` and ``FilterValues`` (``ValueId``, ``ValueName``,
        ``ProductCount``, ``RangeFilterType``); those identifiers are what a
        later ``keyword_search`` call selects from.
        """
        return self.keyword_search(keywords, limit=limit, category_id=category_id)

    def product_change_notifications(
        self, digikey_product_number: str,
    ) -> dict[str, Any]:
        cached = self._pcn_cache.get(digikey_product_number)
        if isinstance(cached, DigiKeyNoRecord):
            raise cached
        if cached is not None:
            return cached
        token = self._user_token()
        path_number = quote(digikey_product_number, safe="")
        url = (
            f"{self.base_url}/ChangeNotifications/v3/Products/{path_number}"
        )
        try:
            response = self._request_json(url, token=token)
        except DigiKeyNoRecord as exc:
            self._pcn_cache[digikey_product_number] = exc
            raise
        self._pcn_cache[digikey_product_number] = response
        return response

    def _user_token(self) -> str:
        """Static token if configured; otherwise the stored login, refreshed if due."""
        if self._three_legged_access_token:
            return self._three_legged_access_token
        if self.token_store is None or not self.token_store.exists():
            raise DigiKeyError(
                "digikey_pcn_not_configured",
                "A three-legged DigiKey login is required for PCN lookup.",
            )
        try:
            data = self.token_store.load()
            if self.token_store.access_token_is_current(data):
                return str(data["access_token"])
            if not self.token_store.refresh_token_is_current(data):
                raise DigiKeyError(
                    "digikey_pcn_login_expired",
                    "The DigiKey user login has expired; run the DigiKey login again.",
                )
            return str(self.token_store.save(self._refresh(data["refresh_token"]))["access_token"])
        except TokenStoreError as exc:
            raise DigiKeyError(exc.code, str(exc)) from exc

    def _refresh(self, refresh_token: str) -> dict[str, Any]:
        if not self.client_secret:
            raise DigiKeyError(
                "digikey_configuration_missing",
                "DIGIKEY_CLIENT_SECRET is not configured.",
            )
        body = urlencode(
            {
                "client_id": self.client_id,
                "client_secret": self.client_secret,
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
            }
        ).encode("ascii")
        try:
            return self._request_json(
                f"{self.base_url}/v1/oauth2/token",
                body=body,
                content_type="application/x-www-form-urlencoded",
                include_api_headers=False,
            )
        except DigiKeyNoRecord as exc:
            raise DigiKeyError(
                "digikey_pcn_login_expired",
                "DigiKey did not accept the stored login; run the DigiKey login again.",
            ) from exc
        except DigiKeyError as exc:
            if exc.code in {"digikey_authentication_failed", "digikey_request_failed"}:
                raise DigiKeyError(
                    "digikey_pcn_login_expired",
                    "DigiKey did not accept the stored login; run the DigiKey login again.",
                ) from exc
            raise

    def _two_legged_token(self) -> str:
        if (
            self._two_legged_access_token
            and time.monotonic() < self._two_legged_expires_at - 30
        ):
            return self._two_legged_access_token
        if not self.client_secret:
            raise DigiKeyError(
                "digikey_configuration_missing",
                "DIGIKEY_CLIENT_SECRET is not configured.",
            )

        body = urlencode(
            {
                "client_id": self.client_id,
                "client_secret": self.client_secret,
                "grant_type": "client_credentials",
            }
        ).encode("ascii")
        payload = self._request_json(
            f"{self.base_url}/v1/oauth2/token",
            body=body,
            content_type="application/x-www-form-urlencoded",
            include_api_headers=False,
        )
        token = payload.get("access_token")
        expires_in = payload.get("expires_in", 600)
        if not isinstance(token, str) or not token:
            raise DigiKeyError(
                "digikey_response_invalid",
                "DigiKey's token response did not include an access token.",
            )
        if not isinstance(expires_in, (int, float)) or expires_in <= 0:
            expires_in = 600
        self._two_legged_access_token = token
        self._two_legged_expires_at = time.monotonic() + float(expires_in)
        return token

    def _request_json(
        self,
        url: str,
        *,
        token: str | None = None,
        body: bytes | None = None,
        content_type: str | None = None,
        include_api_headers: bool = True,
    ) -> dict[str, Any]:
        headers = {"Accept": "application/json"}
        if content_type:
            headers["Content-Type"] = content_type
        if include_api_headers:
            headers.update(
                {
                    "Authorization": f"Bearer {token}",
                    "X-DIGIKEY-Client-Id": self.client_id,
                    "X-DIGIKEY-Locale-Site": self.site,
                    "X-DIGIKEY-Locale-Language": self.language,
                    "X-DIGIKEY-Locale-Currency": self.currency,
                }
            )
            if self.account_id:
                headers["X-DIGIKEY-Account-Id"] = self.account_id

        request = Request(url, data=body, headers=headers)
        try:
            with urlopen(request, timeout=self.timeout_seconds) as response:
                raw = response.read()
        except HTTPError as exc:
            if exc.code == 404:
                if "duplicate products" in _error_message(exc).casefold():
                    # Observed live 2026-09-18 for LM358DR, in the "detail" field.
                    raise DigiKeyDuplicateProducts(
                        "digikey_duplicate_products",
                        "DigiKey lists this part number under several manufacturers.",
                    ) from exc
                raise DigiKeyNoRecord(
                    "digikey_no_record", "DigiKey returned no matching record."
                ) from exc
            if exc.code in {401, 403}:
                raise DigiKeyError(
                    "digikey_authentication_failed",
                    "DigiKey rejected the configured credentials or API access.",
                ) from exc
            if exc.code == 429:
                raise DigiKeyError(
                    "digikey_rate_limited",
                    "DigiKey's request limit was reached.",
                ) from exc
            if exc.code == 400 and (
                "no change notifications" in _error_message(exc).casefold()
            ):
                # The PCN endpoint signals "no notices for this product" with a 400.
                raise DigiKeyNoRecord(
                    "digikey_no_record",
                    "DigiKey has no change notifications for this product.",
                ) from exc
            if exc.code >= 500:
                raise DigiKeyError(
                    "digikey_unavailable",
                    "DigiKey is temporarily unavailable.",
                ) from exc
            raise DigiKeyError(
                "digikey_request_failed",
                f"DigiKey rejected the request with HTTP {exc.code}.",
            ) from exc
        except (URLError, TimeoutError, OSError) as exc:
            raise DigiKeyError(
                "digikey_connection_failed",
                "The DigiKey service could not be reached.",
            ) from exc

        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise DigiKeyError(
                "digikey_response_invalid",
                "DigiKey returned an invalid JSON response.",
            ) from exc
        if not isinstance(payload, dict):
            raise DigiKeyError(
                "digikey_response_invalid",
                "DigiKey returned an unexpected response shape.",
            )
        return payload


def _with_query(url: str, params: dict[str, Any]) -> str:
    """Append the optional query parameters the V4 swagger documents."""
    query = urlencode({k: v for k, v in params.items() if v is not None})
    return f"{url}?{query}" if query else url


def _error_message(error: HTTPError) -> str:
    """DigiKey's error text: "ErrorMessage" (PCN API) or "detail" (Product API)."""
    try:
        payload = json.loads(error.read(4096).decode("utf-8"))
    except (OSError, ValueError, AttributeError):
        return ""
    if not isinstance(payload, dict):
        return ""
    for key in ("ErrorMessage", "detail"):
        message = payload.get(key)
        if isinstance(message, str):
            return message
    return ""


def _load_environment_file(path: Path | None = None) -> None:
    """Load known DigiKey settings from the user's private local file.

    Values already present in the process environment take precedence.
    """
    source = path or _DEFAULT_ENV_FILE
    if not source.exists():
        return
    try:
        lines = source.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise DigiKeyError(
            "digikey_configuration_invalid",
            f"DigiKey settings could not be read from {source}.",
        ) from exc

    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        name, value = stripped.split("=", 1)
        name = name.strip()
        value = value.strip()
        if name not in _DIGIKEY_ENV_KEYS or not value or name in os.environ:
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        if value:
            os.environ[name] = value
