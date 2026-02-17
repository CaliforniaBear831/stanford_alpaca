"""
Sales trend analysis.

Takes raw order data (list of order-line dicts from AmazonClient.get_orders)
and produces ranked product recommendations with:
  - historical daily velocity
  - recent (short-window) velocity
  - trend score  (recent / historical ratio)
  - estimated days of inventory remaining
  - recommended reorder quantity
"""

from __future__ import annotations

import logging
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


@dataclass
class ProductTrend:
    asin: str
    sku: str
    # Average daily units sold over the full history window
    historical_velocity: float
    # Average daily units sold over the recent short window
    recent_velocity: float
    # recent_velocity / historical_velocity  (>1 = accelerating)
    trend_score: float
    # Days of inventory on hand at current velocity
    days_of_supply: float
    # Total units sold in the analysis window
    total_units_sold: int
    # Estimated current selling price on Amazon
    selling_price: Optional[float]
    # Recommended units to order from Alibaba
    reorder_quantity: int
    # Raw daily breakdown: {date_str: units}
    daily_sales: Dict[str, int] = field(default_factory=dict)


class TrendAnalyzer:
    """
    Analyse order line items and produce ranked ProductTrend results.

    Args:
        config: AmazonConfig instance (uses threshold / window fields).
        inventory: Output of AmazonClient.get_inventory() – list of dicts.
    """

    def __init__(self, config: Any, inventory: List[Dict]) -> None:
        self._cfg = config
        # Build a quick lookup: asin -> fulfillable_quantity
        self._inventory: Dict[str, int] = {
            item["asin"]: item.get("fulfillable_quantity", 0)
            for item in inventory
            if item.get("asin")
        }

    # ------------------------------------------------------------------
    # Public
    # ------------------------------------------------------------------

    def analyse(
        self,
        orders: List[Dict],
        selling_prices: Optional[Dict[str, float]] = None,
    ) -> List[ProductTrend]:
        """
        Analyse order lines and return a list of ProductTrend objects sorted
        by trend_score descending (highest momentum first).

        Args:
            orders: Flat list from AmazonClient.get_orders().
            selling_prices: Optional {asin: price} mapping from the Amazon
                            pricing API.  Used to size Alibaba orders.

        Returns:
            List of ProductTrend, sorted by trend_score DESC.
        """
        if not orders:
            logger.warning("No orders supplied to TrendAnalyzer.")
            return []

        selling_prices = selling_prices or {}
        daily_by_asin = self._aggregate_daily(orders)
        trends = []

        today = date.today()
        history_start = today - timedelta(days=self._cfg.min_history_days)
        recent_start = today - timedelta(days=self._cfg.recent_window_days)

        for asin, daily_map in daily_by_asin.items():
            # Identify the SKU (most commonly ordered)
            sku = self._dominant_sku(orders, asin)

            # Historical velocity (full window)
            hist_units = sum(
                v
                for d, v in daily_map.items()
                if self._parse_date(d) >= history_start
            )
            hist_days = max(
                (today - history_start).days, 1
            )
            historical_velocity = hist_units / hist_days

            # Recent velocity
            recent_units = sum(
                v
                for d, v in daily_map.items()
                if self._parse_date(d) >= recent_start
            )
            recent_days = max(self._cfg.recent_window_days, 1)
            recent_velocity = recent_units / recent_days

            # Trend score
            if historical_velocity > 0:
                trend_score = recent_velocity / historical_velocity
            else:
                trend_score = 1.0 if recent_velocity == 0 else float("inf")

            # Days of supply
            stock = self._inventory.get(asin, 0)
            if recent_velocity > 0:
                days_of_supply = stock / recent_velocity
            else:
                days_of_supply = float("inf")

            # Total units in the full window
            total_units = sum(
                v
                for d, v in daily_map.items()
                if self._parse_date(d) >= history_start
            )

            # Reorder quantity: enough stock for reorder_days_of_supply days
            reorder_quantity = max(
                0,
                int(
                    recent_velocity * self._cfg.reorder_days_of_supply - stock
                ),
            )

            trends.append(
                ProductTrend(
                    asin=asin,
                    sku=sku,
                    historical_velocity=round(historical_velocity, 4),
                    recent_velocity=round(recent_velocity, 4),
                    trend_score=round(trend_score, 4),
                    days_of_supply=round(days_of_supply, 1),
                    total_units_sold=total_units,
                    selling_price=selling_prices.get(asin),
                    reorder_quantity=reorder_quantity,
                    daily_sales=daily_map,
                )
            )

        # Sort: highest trend score first; break ties by recent velocity
        trends.sort(key=lambda t: (t.trend_score, t.recent_velocity), reverse=True)

        logger.info(
            "Trend analysis complete: %d products analysed, "
            "%d need reordering.",
            len(trends),
            sum(1 for t in trends if t.reorder_quantity > 0),
        )
        return trends

    def needs_reorder(self, trend: ProductTrend) -> bool:
        """True if this product has fallen below the reorder threshold."""
        return (
            trend.days_of_supply < self._cfg.reorder_days_of_supply
            and trend.recent_velocity >= self._cfg.trending_velocity_threshold
        )

    def filter_trending(self, trends: List[ProductTrend]) -> List[ProductTrend]:
        """Return only products whose recent velocity exceeds the threshold."""
        return [
            t
            for t in trends
            if t.recent_velocity >= self._cfg.trending_velocity_threshold
        ]

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_date(date_str: str) -> date:
        try:
            return datetime.strptime(date_str, "%Y-%m-%d").date()
        except ValueError:
            return date.min

    @staticmethod
    def _aggregate_daily(orders: List[Dict]) -> Dict[str, Dict[str, int]]:
        """
        Aggregate order lines into {asin: {date_str: units}} mapping.
        """
        result: Dict[str, Dict[str, int]] = defaultdict(lambda: defaultdict(int))
        for line in orders:
            asin = line.get("asin")
            order_date = line.get("order_date", "")
            quantity = int(line.get("quantity", 0))
            if asin and order_date:
                result[asin][order_date] += quantity
        return {asin: dict(daily) for asin, daily in result.items()}

    @staticmethod
    def _dominant_sku(orders: List[Dict], asin: str) -> str:
        """Return the most frequently ordered SKU for the given ASIN."""
        counts: Dict[str, int] = defaultdict(int)
        for line in orders:
            if line.get("asin") == asin and line.get("sku"):
                counts[line["sku"]] += int(line.get("quantity", 1))
        if not counts:
            return ""
        return max(counts, key=lambda k: counts[k])

    # ------------------------------------------------------------------
    # Reporting helpers
    # ------------------------------------------------------------------

    @staticmethod
    def summary_table(trends: List[ProductTrend]) -> str:
        """Return a human-readable ASCII table of the top trends."""
        header = (
            f"{'ASIN':12} {'SKU':20} {'Vel(hist)':>10} "
            f"{'Vel(now)':>10} {'Score':>7} {'DaysSupply':>11} "
            f"{'Reorder':>8}"
        )
        separator = "-" * len(header)
        rows = [header, separator]
        for t in trends:
            rows.append(
                f"{t.asin:12} {t.sku:20} {t.historical_velocity:>10.2f} "
                f"{t.recent_velocity:>10.2f} {t.trend_score:>7.2f} "
                f"{t.days_of_supply:>11.1f} {t.reorder_quantity:>8}"
            )
        return "\n".join(rows)
