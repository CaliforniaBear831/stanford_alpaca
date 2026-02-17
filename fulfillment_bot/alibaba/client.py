"""
Alibaba.com / ICBU Open Platform client.

Covers:
  1. Product search (alibaba.open.product.search)
  2. Product detail (alibaba.open.product.detail)
  3. Order creation  (alibaba.open.trade.order.create)

All calls use the HMAC-MD5 signing scheme required by the Alibaba Open Platform.
See: https://openapi.alibaba.com/doc/api/

In dry-run mode (default) order creation is logged but NOT submitted.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional
from urllib.parse import urlencode

import requests

logger = logging.getLogger(__name__)

_GATEWAY = "https://gw.open.alibaba.com/openapi/param2/1/"


@dataclass
class AlibabaProduct:
    product_id: str
    subject: str
    price_usd: float
    moq: int           # Minimum Order Quantity
    supplier_id: str
    supplier_name: str
    image_url: str
    detail_url: str


@dataclass
class OrderResult:
    success: bool
    order_id: Optional[str]
    message: str
    dry_run: bool


class AlibabaClient:
    """Alibaba.com Open Platform client with search and ordering capabilities."""

    def __init__(self, config: Any) -> None:
        """
        Args:
            config: AlibabaConfig dataclass instance.
        """
        self._cfg = config
        self._session = requests.Session()
        self._session.headers.update({"Content-Type": "application/x-www-form-urlencoded"})

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def search_products(
        self,
        keyword: str,
        max_price_usd: Optional[float] = None,
        max_moq: Optional[int] = None,
        page: int = 1,
        page_size: int = 20,
    ) -> List[AlibabaProduct]:
        """
        Search Alibaba for products matching a keyword.

        Args:
            keyword:       Search term (product title / ASIN title).
            max_price_usd: Upper bound on unit price; None = no limit.
            max_moq:       Skip results whose MOQ exceeds this; None = use config default.
            page:          1-indexed result page.
            page_size:     Results per page (max 50).

        Returns:
            List of AlibabaProduct sorted by price ascending.
        """
        max_moq = max_moq or self._cfg.max_moq

        params = {
            "keywords": keyword,
            "pageIndex": page,
            "pageSize": min(page_size, 50),
            "sortType": "price_asc",
            "currency": self._cfg.currency,
        }

        data = self._call("alibaba.open.product.search", params)
        if not data:
            return []

        results = []
        for item in data.get("result", {}).get("products", []):
            try:
                price = self._extract_price(item)
                moq = int(item.get("minOrderQuantity", 1) or 1)

                if max_price_usd is not None and price > max_price_usd:
                    continue
                if moq > max_moq:
                    logger.debug(
                        "Skipping %s: MOQ %d > max %d",
                        item.get("productId"),
                        moq,
                        max_moq,
                    )
                    continue

                results.append(
                    AlibabaProduct(
                        product_id=str(item.get("productId", "")),
                        subject=item.get("subject", ""),
                        price_usd=price,
                        moq=moq,
                        supplier_id=str(item.get("supplierId", "")),
                        supplier_name=item.get("supplierName", ""),
                        image_url=item.get("imageUrl", ""),
                        detail_url=item.get("productUrl", ""),
                    )
                )
            except Exception as exc:
                logger.debug("Skipping malformed product entry: %s", exc)

        logger.info(
            "Alibaba search '%s': %d results (filtered to %d).",
            keyword,
            len(data.get("result", {}).get("products", [])),
            len(results),
        )
        return results

    def get_product_detail(self, product_id: str) -> Optional[Dict]:
        """Fetch full detail for a single Alibaba product ID."""
        return self._call(
            "alibaba.open.product.detail",
            {"productId": product_id, "currency": self._cfg.currency},
        )

    def create_order(
        self,
        product_id: str,
        supplier_id: str,
        quantity: int,
        unit_price_usd: float,
        note: str = "",
    ) -> OrderResult:
        """
        Place a purchase order on Alibaba.

        In dry-run mode (default) the order is NOT submitted; instead the
        intent is logged so it can be reviewed before enabling live trading.

        Args:
            product_id:    Alibaba product ID.
            supplier_id:   Alibaba supplier / member ID.
            quantity:      Units to order.
            unit_price_usd: Agreed unit price.
            note:          Optional note to the supplier.

        Returns:
            OrderResult dataclass.
        """
        total = round(unit_price_usd * quantity, 2)

        if self._cfg.dry_run:
            msg = (
                f"[DRY-RUN] Would order {quantity} × product {product_id} "
                f"from supplier {supplier_id} @ ${unit_price_usd:.2f}/unit "
                f"(total ${total:.2f})."
            )
            logger.info(msg)
            return OrderResult(
                success=True,
                order_id=None,
                message=msg,
                dry_run=True,
            )

        payload = {
            "productId": product_id,
            "supplierId": supplier_id,
            "quantity": quantity,
            "samplePrice": str(unit_price_usd),
            "currency": self._cfg.currency,
            "note": note,
        }

        data = self._call("alibaba.open.trade.order.create", payload)
        if not data:
            return OrderResult(
                success=False,
                order_id=None,
                message="No response from Alibaba order API.",
                dry_run=False,
            )

        result = data.get("result", {})
        if result.get("success"):
            order_id = str(result.get("orderId", ""))
            logger.info(
                "Order placed successfully: orderId=%s, product=%s, qty=%d.",
                order_id,
                product_id,
                quantity,
            )
            return OrderResult(
                success=True,
                order_id=order_id,
                message=f"Order {order_id} created.",
                dry_run=False,
            )
        else:
            error_msg = result.get("errorMessage", str(data))
            logger.error("Order creation failed: %s", error_msg)
            return OrderResult(
                success=False,
                order_id=None,
                message=error_msg,
                dry_run=False,
            )

    # ------------------------------------------------------------------
    # Private: signing + HTTP
    # ------------------------------------------------------------------

    def _sign(self, method: str, params: Dict[str, Any]) -> Dict[str, Any]:
        """
        Build and sign a request using the Alibaba HMAC-MD5 scheme.

        Reference: https://openapi.alibaba.com/doc/api/security
        """
        timestamp = str(int(time.time() * 1000))
        base_params: Dict[str, Any] = {
            "app_key": self._cfg.app_key,
            "method": method,
            "access_token": self._cfg.access_token,
            "timestamp": timestamp,
            "format": "json",
            "v": "2",
            "sign_method": "hmac-md5",
        }
        base_params.update(params)

        # Build sign string: sorted key=value pairs (excluding sign itself)
        sorted_pairs = sorted(base_params.items(), key=lambda x: x[0])
        sign_str = self._cfg.app_secret + "".join(
            f"{k}{v}" for k, v in sorted_pairs
        ) + self._cfg.app_secret

        signature = hmac.new(
            self._cfg.app_secret.encode("utf-8"),
            sign_str.encode("utf-8"),
            hashlib.md5,
        ).hexdigest().upper()

        base_params["sign"] = signature
        return base_params

    def _call(self, method: str, params: Dict[str, Any]) -> Optional[Dict]:
        """Execute a signed API call and return parsed JSON payload."""
        signed = self._sign(method, params)
        url = f"{_GATEWAY}{method}/param2"

        try:
            resp = self._session.post(url, data=urlencode(signed), timeout=15)
            resp.raise_for_status()
            body = resp.json()
        except requests.RequestException as exc:
            logger.error("Alibaba API request failed (%s): %s", method, exc)
            return None
        except json.JSONDecodeError as exc:
            logger.error("Alibaba API returned invalid JSON (%s): %s", method, exc)
            return None

        error_response = body.get("error_response")
        if error_response:
            logger.error(
                "Alibaba API error (%s): code=%s msg=%s",
                method,
                error_response.get("code"),
                error_response.get("zh_desc") or error_response.get("en_desc"),
            )
            return None

        return body

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _extract_price(item: Dict) -> float:
        """
        Extract the unit price in USD from a search result item.
        Alibaba returns price as a range string like '1.50-3.00'.
        We use the lower bound.
        """
        price_range = item.get("priceRange", "0")
        try:
            low = str(price_range).split("-")[0].strip()
            return float(low)
        except (ValueError, IndexError):
            return 0.0

    def best_match(
        self,
        keyword: str,
        max_price_usd: float,
        max_moq: Optional[int] = None,
    ) -> Optional[AlibabaProduct]:
        """
        Return the cheapest qualifying Alibaba product for a keyword.

        Args:
            keyword:       Search term.
            max_price_usd: Maximum acceptable unit price.
            max_moq:       Maximum acceptable MOQ.

        Returns:
            The lowest-price AlibabaProduct, or None if nothing qualifies.
        """
        products = self.search_products(
            keyword=keyword,
            max_price_usd=max_price_usd,
            max_moq=max_moq,
        )
        if not products:
            return None
        # search_products returns sorted by price asc already
        return products[0]
