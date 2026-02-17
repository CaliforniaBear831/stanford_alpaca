"""Qualer API client for pulling CMMS data.

Handles authentication (login / token refresh) and provides methods for the
most common CMMS queries: assets, service records, maintenance plans,
service forecasts, asset pools, and reservations.

Usage:
    from qualer_api import QualerClient, QualerConfig

    config = QualerConfig()          # reads from .env / environment
    client = QualerClient(config)
    client.login()

    assets = client.get_assets()
    records = client.get_service_records(from_date="2025-01-01")
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Dict, List, Optional

import requests

from qualer_api.config import QualerConfig

logger = logging.getLogger(__name__)


class QualerAPIError(Exception):
    """Raised when the Qualer API returns an error response."""

    def __init__(self, status_code: int, detail: str):
        self.status_code = status_code
        self.detail = detail
        super().__init__(f"Qualer API error {status_code}: {detail}")


class QualerClient:
    """Thin wrapper around the Qualer Integration REST API."""

    def __init__(self, config: QualerConfig | None = None):
        self.config = config or QualerConfig()
        self.config.validate()

        self.base_url = self.config.base_url.rstrip("/")
        self.session = requests.Session()
        self.session.headers.update({"Content-Type": "application/json"})

        self._access_token: str | None = None
        self._refresh_token: str | None = None

    # ------------------------------------------------------------------
    # Authentication
    # ------------------------------------------------------------------

    def login(self) -> Dict[str, Any]:
        """Authenticate with the Qualer API and store the access token."""
        resp = self._post(
            "/login",
            json={
                "userName": self.config.username,
                "password": self.config.password,
            },
            authenticated=False,
        )
        self._access_token = resp.get("accessToken") or resp.get("access_token")
        self._refresh_token = resp.get("refreshToken") or resp.get("refresh_token")
        self.session.headers.update(
            {"Authorization": f"Bearer {self._access_token}"}
        )
        logger.info("Authenticated with Qualer API as %s", self.config.username)
        return resp

    def refresh(self) -> Dict[str, Any]:
        """Refresh the access token using the stored refresh token."""
        if not self._refresh_token:
            raise QualerAPIError(401, "No refresh token available; call login() first")
        resp = self._post(
            "/refresh",
            json={"refreshToken": self._refresh_token},
            authenticated=False,
        )
        self._access_token = resp.get("accessToken") or resp.get("access_token")
        self._refresh_token = resp.get("refreshToken") or resp.get("refresh_token")
        self.session.headers.update(
            {"Authorization": f"Bearer {self._access_token}"}
        )
        logger.info("Refreshed Qualer API token")
        return resp

    def logout(self) -> None:
        """Terminate the current API session."""
        self._post("/logout")
        self._access_token = None
        self._refresh_token = None
        self.session.headers.pop("Authorization", None)
        logger.info("Logged out of Qualer API")

    # ------------------------------------------------------------------
    # Assets
    # ------------------------------------------------------------------

    def get_assets(
        self,
        page: int = 1,
        page_size: int = 50,
    ) -> List[Dict[str, Any]]:
        """Retrieve a paginated list of all assets."""
        return self._get(
            "/api/v1/assets",
            params={"pageNumber": page, "pageSize": page_size},
        )

    def get_asset(self, asset_id: int) -> Dict[str, Any]:
        """Retrieve a single asset by ID."""
        return self._get(f"/api/assets/{asset_id}")

    def get_assets_by_serial(
        self, serial_number: str, page: int = 1, page_size: int = 50
    ) -> List[Dict[str, Any]]:
        """Look up assets by serial number."""
        return self._get(
            f"/api/assets/byserialnumber/{serial_number}",
            params={"pageNumber": page, "pageSize": page_size},
        )

    def get_assets_by_barcode(
        self, barcode: str, page: int = 1, page_size: int = 50
    ) -> List[Dict[str, Any]]:
        """Look up assets by barcode."""
        return self._get(
            f"/api/assets/bybarcode/{barcode}",
            params={"pageNumber": page, "pageSize": page_size},
        )

    def get_assets_by_tag(
        self, asset_tag: str, page: int = 1, page_size: int = 50
    ) -> List[Dict[str, Any]]:
        """Look up assets by asset tag."""
        return self._get(
            f"/api/assets/byassettag/{asset_tag}",
            params={"pageNumber": page, "pageSize": page_size},
        )

    def get_assets_by_pool(
        self, pool_id: int, page: int = 1, page_size: int = 50
    ) -> List[Dict[str, Any]]:
        """List assets belonging to a specific asset pool."""
        return self._get(
            f"/api/assets/byassetpool/{pool_id}",
            params={"pageNumber": page, "pageSize": page_size},
        )

    def get_assets_by_equipment(
        self, equipment_id: int, page: int = 1, page_size: int = 50
    ) -> List[Dict[str, Any]]:
        """List assets for a given equipment/product ID."""
        return self._get(
            f"/api/assets/byequipmentid/{equipment_id}",
            params={"pageNumber": page, "pageSize": page_size},
        )

    def get_assets_by_attribute(
        self, name: str, value: str
    ) -> List[Dict[str, Any]]:
        """Look up assets by a custom attribute name/value pair."""
        return self._get(
            "/api/assets/byattribute",
            params={"name": name, "value": value},
        )

    def get_assets_by_filter(
        self,
        filter_type: str = "DueForService",
        search: str = "",
        page: int = 1,
        page_size: int = 50,
    ) -> Dict[str, Any]:
        """Retrieve the asset manager list with a predefined filter.

        filter_type options: DueForService, RecentlyServiced, NotServiced, etc.
        """
        return self._get(
            "/api/assets/byfilter",
            params={
                "filterType": filter_type,
                "searchString": search,
                "page": page,
                "pageSize": page_size,
            },
        )

    def get_asset_counters(self, search: str = "") -> Dict[str, Any]:
        """Get asset manager dashboard counters."""
        return self._get(
            "/api/assets/counters",
            params={"searchString": search},
        )

    # ------------------------------------------------------------------
    # Asset Attributes
    # ------------------------------------------------------------------

    def get_asset_attributes(self, asset_id: int) -> List[Dict[str, Any]]:
        """Retrieve custom attributes for an asset."""
        return self._get(f"/api/assets/{asset_id}/attributes")

    # ------------------------------------------------------------------
    # Asset Maintenance Plans
    # ------------------------------------------------------------------

    def get_maintenance_plans(self, asset_id: int) -> List[Dict[str, Any]]:
        """List all maintenance/service plans for an asset."""
        return self._get(f"/api/assets/{asset_id}/plans")

    def get_maintenance_plan(
        self, asset_id: int, plan_id: int
    ) -> Dict[str, Any]:
        """Get a specific maintenance plan."""
        return self._get(f"/api/assets/{asset_id}/plans/{plan_id}")

    def get_next_service(self, asset_id: int, plan_id: int) -> Dict[str, Any]:
        """Get next scheduled service date for a plan."""
        return self._get(f"/api/assets/{asset_id}/nextservice/{plan_id}")

    # ------------------------------------------------------------------
    # Asset Service Records
    # ------------------------------------------------------------------

    def get_service_records(
        self,
        asset_id: Optional[int] = None,
        serial_number: Optional[str] = None,
        from_date: Optional[str] = None,
        to_date: Optional[str] = None,
        page: int = 1,
        page_size: int = 50,
    ) -> List[Dict[str, Any]]:
        """Retrieve service records with optional filters.

        Dates should be ISO 8601 strings, e.g. '2025-01-01' or
        '2025-01-01T00:00:00Z'.
        """
        params: Dict[str, Any] = {"pageNumber": page, "pageSize": page_size}
        if asset_id is not None:
            params["assetId"] = asset_id
        if serial_number is not None:
            params["serialNumber"] = serial_number
        if from_date is not None:
            params["from"] = from_date
        if to_date is not None:
            params["to"] = to_date
        return self._get("/api/v1/assetservicerecords", params=params)

    def get_service_record(self, record_id: int) -> Dict[str, Any]:
        """Get a single service record by ID."""
        return self._get(f"/api/assetservicerecords/{record_id}")

    def get_asset_service_records(self, asset_id: int) -> List[Dict[str, Any]]:
        """Get all service records for a specific asset."""
        return self._get(f"/api/assets/{asset_id}/assetservicerecords")

    # ------------------------------------------------------------------
    # Asset Measurements
    # ------------------------------------------------------------------

    def get_measurements(
        self,
        asset_id: int,
        from_date: Optional[str] = None,
        to_date: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Retrieve measurement data for an asset within a date range."""
        params: Dict[str, Any] = {}
        if from_date:
            params["from"] = from_date
        if to_date:
            params["to"] = to_date
        return self._get(f"/api/assets/{asset_id}/measurements", params=params)

    # ------------------------------------------------------------------
    # Service Forecasts
    # ------------------------------------------------------------------

    def get_service_forecast(self) -> List[Dict[str, Any]]:
        """Get the service forecast for all assets."""
        return self._get("/api/assetserviceforecast")

    def get_client_service_forecast(
        self, client_company_id: int
    ) -> List[Dict[str, Any]]:
        """Get the service forecast for a specific client company."""
        return self._get(
            f"/api/assetserviceforecast/client/{client_company_id}"
        )

    # ------------------------------------------------------------------
    # Asset Pools
    # ------------------------------------------------------------------

    def get_asset_pools(self) -> List[Dict[str, Any]]:
        """List all asset pools."""
        return self._get("/api/assetpools")

    def get_asset_pool(self, pool_id: int) -> Dict[str, Any]:
        """Get a single asset pool by ID."""
        return self._get(f"/api/assetpools/{pool_id}")

    # ------------------------------------------------------------------
    # Reservations
    # ------------------------------------------------------------------

    def get_reservations(
        self,
        from_date: Optional[str] = None,
        to_date: Optional[str] = None,
        asset_id: Optional[int] = None,
        serial_number: Optional[str] = None,
        asset_tag: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Retrieve asset reservations with optional filters."""
        params: Dict[str, Any] = {}
        if from_date:
            params["from"] = from_date
        if to_date:
            params["to"] = to_date
        if asset_id is not None:
            params["assetId"] = asset_id
        if serial_number:
            params["serialNumber"] = serial_number
        if asset_tag:
            params["assetTag"] = asset_tag
        return self._get("/api/assetsreservations", params=params)

    # ------------------------------------------------------------------
    # Documents & Images
    # ------------------------------------------------------------------

    def get_asset_images(self, asset_id: int) -> Dict[str, Any]:
        """Get URLs for images attached to an asset."""
        return self._get(f"/api/assets/{asset_id}/images")

    def get_asset_documents(self, asset_id: int) -> Dict[str, Any]:
        """Get documents attached to an asset."""
        return self._get(f"/api/assets/{asset_id}/documents")

    def get_service_record_documents(self, record_id: int) -> Any:
        """Get documents attached to a service record."""
        return self._get(f"/api/assetservicerecords/{record_id}/documents")

    # ------------------------------------------------------------------
    # Companies (account info)
    # ------------------------------------------------------------------

    def get_my_companies(self) -> List[Dict[str, Any]]:
        """Get the list of companies the authenticated user belongs to."""
        return self._get("/me/companies")

    # ------------------------------------------------------------------
    # Internal HTTP helpers
    # ------------------------------------------------------------------

    def _get(
        self, path: str, params: Dict[str, Any] | None = None
    ) -> Any:
        return self._request("GET", path, params=params)

    def _post(
        self,
        path: str,
        json: Any = None,
        authenticated: bool = True,
    ) -> Any:
        return self._request("POST", path, json=json, authenticated=authenticated)

    def _request(
        self,
        method: str,
        path: str,
        params: Dict[str, Any] | None = None,
        json: Any = None,
        authenticated: bool = True,
    ) -> Any:
        url = f"{self.base_url}{path}"
        headers: Dict[str, str] = {}
        if authenticated:
            headers["domain"] = self.config.domain

        resp = self.session.request(
            method, url, params=params, json=json, headers=headers
        )

        if resp.status_code == 401 and authenticated and self._refresh_token:
            logger.info("Access token expired, attempting refresh...")
            self.refresh()
            resp = self.session.request(
                method, url, params=params, json=json, headers=headers
            )

        if not resp.ok:
            detail = resp.text
            try:
                detail = resp.json()
            except ValueError:
                pass
            raise QualerAPIError(resp.status_code, str(detail))

        if resp.status_code == 204:
            return None
        try:
            return resp.json()
        except ValueError:
            return resp.text
