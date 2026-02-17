"""
FulfillmentBot – main orchestration.

Run cycle:
  1. Fetch Amazon inventory snapshot.
  2. Fetch Amazon order history (configurable look-back).
  3. Run TrendAnalyzer to score each product.
  4. For the top-N trending products that need a reorder:
       a. Look up the current Amazon selling price.
       b. Search Alibaba for a matching product at a viable cost ratio.
       c. Place (or log, in dry-run mode) a purchase order.
  5. Return a structured RunReport.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ..amazon.client import AmazonClient
from ..alibaba.client import AlibabaClient, AlibabaProduct, OrderResult
from ..analysis.trend_analyzer import ProductTrend, TrendAnalyzer

logger = logging.getLogger(__name__)


@dataclass
class PurchaseDecision:
    trend: ProductTrend
    alibaba_product: Optional[AlibabaProduct]
    order_result: Optional[OrderResult]
    skip_reason: Optional[str] = None

    @property
    def ordered(self) -> bool:
        return self.order_result is not None and self.order_result.success


@dataclass
class RunReport:
    trends_analysed: int
    trending_count: int
    reorder_candidates: int
    decisions: List[PurchaseDecision] = field(default_factory=list)

    @property
    def orders_placed(self) -> int:
        return sum(1 for d in self.decisions if d.ordered and not (d.order_result and d.order_result.dry_run))

    @property
    def dry_run_orders(self) -> int:
        return sum(1 for d in self.decisions if d.ordered and d.order_result and d.order_result.dry_run)

    def summary(self) -> str:
        lines = [
            "=== Fulfillment Bot Run Report ===",
            f"Products analysed  : {self.trends_analysed}",
            f"Trending products  : {self.trending_count}",
            f"Reorder candidates : {self.reorder_candidates}",
            f"Orders placed      : {self.orders_placed}",
            f"Dry-run orders     : {self.dry_run_orders}",
            "",
            "--- Decisions ---",
        ]
        for d in self.decisions:
            status = "ORDERED" if d.ordered else "SKIPPED"
            reason = d.skip_reason or (d.order_result.message if d.order_result else "")
            ali = d.alibaba_product
            lines.append(
                f"[{status}] ASIN={d.trend.asin} SKU={d.trend.sku} "
                f"reorder_qty={d.trend.reorder_quantity} "
                + (
                    f"ali_product={ali.product_id} price=${ali.price_usd:.2f} MOQ={ali.moq}"
                    if ali else "no_alibaba_match"
                )
                + (f" | {reason}" if reason else "")
            )
        return "\n".join(lines)


class FulfillmentBot:
    """
    Orchestrates Amazon trend analysis and Alibaba purchasing.

    Args:
        config: BotConfig instance (see config.py).
    """

    def __init__(self, config: Any) -> None:
        self._cfg = config
        self._amazon = AmazonClient(config.amazon)
        self._alibaba = AlibabaClient(config.alibaba)

    # ------------------------------------------------------------------
    # Public
    # ------------------------------------------------------------------

    def run(self) -> RunReport:
        """
        Execute one full analysis-and-purchase cycle.

        Returns:
            RunReport with all decisions and results.
        """
        logger.info("Starting fulfillment bot run.")

        # 1. Amazon: inventory
        inventory = self._amazon.get_inventory()
        logger.info("Inventory: %d SKUs.", len(inventory))

        # 2. Amazon: order history
        orders = self._amazon.get_orders(days=self._cfg.amazon.min_history_days)
        logger.info("Order lines fetched: %d.", len(orders))

        if not orders:
            logger.warning("No orders found – nothing to analyse.")
            return RunReport(
                trends_analysed=0,
                trending_count=0,
                reorder_candidates=0,
            )

        # 3. Trend analysis
        analyzer = TrendAnalyzer(config=self._cfg.amazon, inventory=inventory)
        trends: List[ProductTrend] = analyzer.analyse(orders)

        # Log summary table
        if trends:
            logger.info("\n%s", analyzer.summary_table(trends))

        trending = analyzer.filter_trending(trends)
        reorder_candidates = [t for t in trending if analyzer.needs_reorder(t)]

        logger.info(
            "%d total | %d trending | %d need reorder.",
            len(trends),
            len(trending),
            len(reorder_candidates),
        )

        # 4. Alibaba sourcing for top-N candidates
        top_candidates = reorder_candidates[: self._cfg.top_n_products]
        decisions = self._source_and_order(top_candidates)

        report = RunReport(
            trends_analysed=len(trends),
            trending_count=len(trending),
            reorder_candidates=len(reorder_candidates),
            decisions=decisions,
        )

        logger.info("\n%s", report.summary())
        return report

    # ------------------------------------------------------------------
    # Private
    # ------------------------------------------------------------------

    def _source_and_order(
        self, candidates: List[ProductTrend]
    ) -> List[PurchaseDecision]:
        decisions: List[PurchaseDecision] = []

        for trend in candidates:
            decision = self._process_candidate(trend)
            decisions.append(decision)

        return decisions

    def _process_candidate(self, trend: ProductTrend) -> PurchaseDecision:
        """Find and optionally order the best Alibaba match for a trending ASIN."""

        # --- Selling price ---
        selling_price = trend.selling_price
        if selling_price is None:
            selling_price = self._amazon.get_listing_price(trend.asin)
            trend.selling_price = selling_price

        if not selling_price:
            logger.warning(
                "No selling price for ASIN %s – skipping.", trend.asin
            )
            return PurchaseDecision(
                trend=trend,
                alibaba_product=None,
                order_result=None,
                skip_reason="Could not determine Amazon selling price.",
            )

        # --- Max cost we are willing to pay ---
        max_cost = round(selling_price * self._cfg.alibaba.max_cost_ratio, 2)

        # --- Alibaba search ---
        # Use ASIN as the search keyword; real implementation could use the
        # Amazon product title via the Catalog Items API for better matches.
        keyword = trend.asin
        ali_product = self._alibaba.best_match(
            keyword=keyword,
            max_price_usd=max_cost,
        )

        if ali_product is None:
            logger.info(
                "No Alibaba match for ASIN %s at ≤$%.2f (cost ratio %.0f%%).",
                trend.asin,
                max_cost,
                self._cfg.alibaba.max_cost_ratio * 100,
            )
            return PurchaseDecision(
                trend=trend,
                alibaba_product=None,
                order_result=None,
                skip_reason=f"No Alibaba match at ≤${max_cost:.2f}/unit.",
            )

        # Ensure MOQ does not exceed our reorder quantity unnecessarily
        quantity = max(trend.reorder_quantity, ali_product.moq)

        # --- Place order ---
        order_result = self._alibaba.create_order(
            product_id=ali_product.product_id,
            supplier_id=ali_product.supplier_id,
            quantity=quantity,
            unit_price_usd=ali_product.price_usd,
            note=f"Reorder for Amazon ASIN {trend.asin} / SKU {trend.sku}",
        )

        return PurchaseDecision(
            trend=trend,
            alibaba_product=ali_product,
            order_result=order_result,
        )

    # ------------------------------------------------------------------
    # Convenience
    # ------------------------------------------------------------------

    def dry_run_report(self) -> RunReport:
        """
        Same as run() but forces dry_run=True regardless of config.
        Useful for scheduled previews / CI checks.
        """
        original = self._cfg.alibaba.dry_run
        self._cfg.alibaba.dry_run = True
        try:
            return self.run()
        finally:
            self._cfg.alibaba.dry_run = original
