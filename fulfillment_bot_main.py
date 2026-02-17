#!/usr/bin/env python3
"""
Fulfillment Bot CLI entry point.

Usage:
    python fulfillment_bot_main.py run [--config CONFIG] [--dry-run]
    python fulfillment_bot_main.py trends [--config CONFIG] [--days DAYS]
    python fulfillment_bot_main.py search KEYWORD [--config CONFIG] [--max-price PRICE]

Commands:
    run      Full cycle: fetch Amazon sales, analyse trends, source from Alibaba.
    trends   Show trend analysis report without making any purchases.
    search   Search Alibaba for a product keyword and display results.
"""

import logging
import sys
import argparse

from fulfillment_bot.config import load_config
from fulfillment_bot.core.bot import FulfillmentBot
from fulfillment_bot.amazon.client import AmazonClient
from fulfillment_bot.analysis.trend_analyzer import TrendAnalyzer
from fulfillment_bot.alibaba.client import AlibabaClient


def _setup_logging(level: str, log_file: str | None) -> None:
    handlers = [logging.StreamHandler(sys.stdout)]
    if log_file:
        handlers.append(logging.FileHandler(log_file))
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=handlers,
    )


def cmd_run(args: argparse.Namespace) -> None:
    cfg = load_config(args.config)
    if args.dry_run:
        cfg.alibaba.dry_run = True

    _setup_logging(cfg.log_level, cfg.log_file)

    bot = FulfillmentBot(cfg)
    report = bot.run()
    print(report.summary())


def cmd_trends(args: argparse.Namespace) -> None:
    cfg = load_config(args.config)
    _setup_logging(cfg.log_level, cfg.log_file)

    amazon = AmazonClient(cfg.amazon)
    inventory = amazon.get_inventory()
    orders = amazon.get_orders(days=args.days or cfg.amazon.min_history_days)

    analyzer = TrendAnalyzer(config=cfg.amazon, inventory=inventory)
    trends = analyzer.analyse(orders)

    print(analyzer.summary_table(trends))
    print(f"\nTotal products: {len(trends)}")
    trending = analyzer.filter_trending(trends)
    print(f"Trending (≥{cfg.amazon.trending_velocity_threshold} units/day): {len(trending)}")
    reorder = [t for t in trending if analyzer.needs_reorder(t)]
    print(f"Need reorder (<{cfg.amazon.reorder_days_of_supply} days supply): {len(reorder)}")


def cmd_search(args: argparse.Namespace) -> None:
    cfg = load_config(args.config)
    _setup_logging(cfg.log_level, None)

    client = AlibabaClient(cfg.alibaba)
    products = client.search_products(
        keyword=args.keyword,
        max_price_usd=args.max_price,
    )

    if not products:
        print("No products found.")
        return

    print(f"{'ID':15} {'Price':>8} {'MOQ':>6}  {'Subject'}")
    print("-" * 80)
    for p in products:
        print(f"{p.product_id:15} ${p.price_usd:>7.2f} {p.moq:>6}  {p.subject[:50]}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Fulfillment Bot: Amazon trend analysis + Alibaba purchasing."
    )
    parser.add_argument(
        "--config", "-c",
        default="config.yaml",
        help="Path to YAML config file (default: config.yaml).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # run
    p_run = sub.add_parser("run", help="Full analysis and purchase cycle.")
    p_run.add_argument(
        "--dry-run", action="store_true",
        help="Log intended orders without submitting to Alibaba.",
    )
    p_run.set_defaults(func=cmd_run)

    # trends
    p_trends = sub.add_parser("trends", help="Show trend report (no purchases).")
    p_trends.add_argument(
        "--days", type=int, default=None,
        help="Number of days of order history to analyse.",
    )
    p_trends.set_defaults(func=cmd_trends)

    # search
    p_search = sub.add_parser("search", help="Search Alibaba for a product.")
    p_search.add_argument("keyword", help="Search keyword.")
    p_search.add_argument(
        "--max-price", type=float, default=None,
        help="Maximum unit price in USD.",
    )
    p_search.set_defaults(func=cmd_search)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
