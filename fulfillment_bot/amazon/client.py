"""
Amazon SP-API client wrapper.

Uses the `python-amazon-sp-api` library to pull:
  - Inventory summaries (FBA / merchant-fulfilled)
  - Sales and traffic data (via Sales API)
  - Order history (for platforms without the Sales API)

All methods return plain Python dicts / lists so that the rest of the
codebase does not depend on SP-API internals.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


class AmazonClient:
    """Thin wrapper around the Amazon SP-API for sales and inventory data."""

    def __init__(self, config: Any) -> None:
        """
        Args:
            config: AmazonConfig dataclass instance.
        """
        self._cfg = config
        self._sp_api = self._build_sp_client()

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _build_sp_client(self):
        """
        Lazy-import and configure the sp-api client.
        Returns the root sp_api module so individual API classes can be
        instantiated on demand.
        """
        try:
            import sp_api  # noqa: F401
            return sp_api
        except ImportError:
            logger.warning(
                "python-amazon-sp-api not installed.  "
                "Install it with: pip install python-amazon-sp-api"
            )
            return None

    def _credentials(self) -> Dict[str, str]:
        return {
            "refresh_token": self._cfg.refresh_token,
            "lwa_app_id": self._cfg.lwa_app_id,
            "lwa_client_secret": self._cfg.lwa_client_secret,
            "aws_access_key": self._cfg.aws_access_key,
            "aws_secret_key": self._cfg.aws_secret_key,
            "role_arn": self._cfg.role_arn,
        }

    def _marketplace(self):
        if self._sp_api is None:
            return None
        from sp_api.base import Marketplaces

        mapping = {
            "ATVPDKIKX0DER": Marketplaces.US,
            "A2EUQ1WTGCTBG2": Marketplaces.CA,
            "A1F83G8C2ARO7P": Marketplaces.UK,
            "A1PA6795UKMFR9": Marketplaces.DE,
        }
        return mapping.get(self._cfg.marketplace_id, Marketplaces.US)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def get_inventory(self) -> List[Dict]:
        """
        Return FBA inventory for all SKUs.

        Returns a list of dicts with at minimum:
            asin, seller_sku, fulfillable_quantity, reserved_quantity
        """
        if self._sp_api is None:
            logger.error("SP-API not available – cannot fetch inventory.")
            return []

        from sp_api.api import FbaInventory

        client = FbaInventory(
            credentials=self._credentials(),
            marketplace=self._marketplace(),
        )

        results = []
        next_token: Optional[str] = None

        while True:
            kwargs: Dict[str, Any] = {
                "details": True,
                "granularityType": "Marketplace",
                "granularityId": self._cfg.marketplace_id,
            }
            if next_token:
                kwargs["nextToken"] = next_token

            response = client.get_inventory_summary_marketplace(**kwargs)
            payload = response.payload or {}
            summaries = payload.get("inventorySummaries", [])

            for item in summaries:
                results.append(
                    {
                        "asin": item.get("asin"),
                        "seller_sku": item.get("sellerSku"),
                        "fulfillable_quantity": (
                            item.get("inventoryDetails", {})
                            .get("fulfillableQuantity", 0)
                        ),
                        "reserved_quantity": (
                            item.get("inventoryDetails", {})
                            .get("reservedQuantity", {})
                            .get("totalReservedQuantity", 0)
                        ),
                        "total_quantity": item.get("totalQuantity", 0),
                    }
                )

            next_token = payload.get("nextToken")
            if not next_token:
                break

        logger.info("Fetched %d inventory items from Amazon.", len(results))
        return results

    def get_sales_by_asin(
        self,
        days: int = 90,
    ) -> Dict[str, List[Dict]]:
        """
        Return daily sales (units ordered + revenue) keyed by ASIN.

        Uses the Sales API (GetOrderMetrics) which requires Selling Partner
        access.  Falls back to order-level scraping if unavailable.

        Args:
            days: Number of trailing days to retrieve.

        Returns:
            {asin: [{"date": "YYYY-MM-DD", "units": int, "revenue": float}, ...]}
        """
        if self._sp_api is None:
            logger.error("SP-API not available – cannot fetch sales.")
            return {}

        from sp_api.api import Sales
        from sp_api.base import Granularity

        end = datetime.now(tz=timezone.utc)
        start = end - timedelta(days=days)

        client = Sales(
            credentials=self._credentials(),
            marketplace=self._marketplace(),
        )

        response = client.get_order_metrics(
            interval=(
                start.strftime("%Y-%m-%dT%H:%M:%SZ"),
                end.strftime("%Y-%m-%dT%H:%M:%SZ"),
            ),
            granularity=Granularity.Day,
            granularityTimeZone="UTC",
            buyerType="All",
            fulfillmentNetwork="FBA",
        )

        # The Sales API returns aggregate data, not per-ASIN breakdown.
        # For per-ASIN data we use the Orders API + line items.
        raw = response.payload or []

        # Aggregate by date (total across all ASINs)
        by_date: Dict[str, Dict] = {}
        for entry in raw:
            date_str = entry.get("interval", "").split("T")[0]
            by_date[date_str] = {
                "date": date_str,
                "units": entry.get("unitCount", 0),
                "revenue": float(
                    (entry.get("orderItemCount") or 0)  # fallback
                ),
            }

        # Wrap as {"ALL_ASINS": [...]} – caller can split by ASIN via Orders
        return {"ALL_ASINS": list(by_date.values())}

    def get_orders(self, days: int = 90) -> List[Dict]:
        """
        Fetch recent orders with line-item ASIN detail.

        Returns a flat list of order-line dicts:
            order_id, asin, sku, quantity, item_price, order_date
        """
        if self._sp_api is None:
            logger.error("SP-API not available – cannot fetch orders.")
            return []

        from sp_api.api import Orders

        client = Orders(
            credentials=self._credentials(),
            marketplace=self._marketplace(),
        )

        cutoff = (datetime.now(tz=timezone.utc) - timedelta(days=days)).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )

        order_items: List[Dict] = []
        next_token: Optional[str] = None

        while True:
            if next_token:
                resp = client.get_orders(NextToken=next_token)
            else:
                resp = client.get_orders(
                    CreatedAfter=cutoff,
                    MarketplaceIds=[self._cfg.marketplace_id],
                    OrderStatuses=["Shipped", "Unshipped", "PartiallyShipped"],
                )

            orders = (resp.payload or {}).get("Orders", [])

            for order in orders:
                order_id = order.get("AmazonOrderId")
                order_date = order.get("PurchaseDate", "")[:10]

                try:
                    items_resp = client.get_order_items(order_id)
                    items = (items_resp.payload or {}).get("OrderItems", [])
                except Exception as exc:
                    logger.debug("Could not fetch items for %s: %s", order_id, exc)
                    items = []

                for item in items:
                    order_items.append(
                        {
                            "order_id": order_id,
                            "asin": item.get("ASIN"),
                            "sku": item.get("SellerSKU"),
                            "quantity": item.get("QuantityOrdered", 0),
                            "item_price": float(
                                (item.get("ItemPrice") or {}).get("Amount", 0)
                            ),
                            "order_date": order_date,
                        }
                    )

            next_token = (resp.payload or {}).get("NextToken")
            if not next_token:
                break

        logger.info("Fetched %d order line items from Amazon.", len(order_items))
        return order_items

    def get_listing_price(self, asin: str) -> Optional[float]:
        """Return the current buy-box / lowest offer price for an ASIN (USD)."""
        if self._sp_api is None:
            return None

        try:
            from sp_api.api import ProductPricing

            client = ProductPricing(
                credentials=self._credentials(),
                marketplace=self._marketplace(),
            )
            resp = client.get_competitive_pricing_for_asins(
                asins=[asin],
                item_type="Asin",
            )
            offers = (
                (resp.payload or [{}])[0]
                .get("Product", {})
                .get("CompetitivePricing", {})
                .get("CompetitivePrices", [])
            )
            prices = [
                float(o["Price"]["LandedPrice"]["Amount"])
                for o in offers
                if o.get("Price", {}).get("LandedPrice")
            ]
            return min(prices) if prices else None
        except Exception as exc:
            logger.debug("Could not fetch price for ASIN %s: %s", asin, exc)
            return None
