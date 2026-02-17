#!/usr/bin/env python3
"""Example script: pull CMMS data from the Qualer API.

Before running, make sure you have:
  1. Copied .env.example to .env and filled in your credentials.
  2. Installed dependencies:  pip install -r qualer_requirements.txt

Usage:
  python qualer_example.py                      # list first page of assets
  python qualer_example.py --action records      # list recent service records
  python qualer_example.py --action forecast     # show service forecast
  python qualer_example.py --action pools        # list asset pools
  python qualer_example.py --action asset --id 123  # get single asset details
"""

import argparse
import json
import sys

from qualer_api import QualerClient, QualerConfig


def print_json(data):
    """Pretty-print a JSON-serialisable object."""
    print(json.dumps(data, indent=2, default=str))


def main():
    parser = argparse.ArgumentParser(description="Pull CMMS data from Qualer")
    parser.add_argument(
        "--action",
        choices=["assets", "asset", "records", "forecast", "pools", "plans", "search"],
        default="assets",
        help="Which data to pull (default: assets)",
    )
    parser.add_argument("--id", type=int, help="Asset or record ID (for single-item lookups)")
    parser.add_argument("--serial", type=str, help="Serial number to search for")
    parser.add_argument("--barcode", type=str, help="Barcode to search for")
    parser.add_argument("--tag", type=str, help="Asset tag to search for")
    parser.add_argument("--from-date", type=str, help="Start date filter (ISO 8601)")
    parser.add_argument("--to-date", type=str, help="End date filter (ISO 8601)")
    parser.add_argument("--page", type=int, default=1, help="Page number (default: 1)")
    parser.add_argument("--page-size", type=int, default=50, help="Page size (default: 50)")
    args = parser.parse_args()

    # --- Initialise client ---
    config = QualerConfig()
    client = QualerClient(config)

    print(f"Logging in as {config.username} on domain '{config.domain}'...")
    client.login()
    print("Authenticated successfully.\n")

    # --- Dispatch ---
    try:
        if args.action == "assets":
            print(f"Fetching assets (page {args.page})...")
            data = client.get_assets(page=args.page, page_size=args.page_size)
            print_json(data)

        elif args.action == "asset":
            if not args.id:
                sys.exit("--id is required for the 'asset' action")
            print(f"Fetching asset {args.id}...")
            data = client.get_asset(args.id)
            print_json(data)

        elif args.action == "records":
            print("Fetching service records...")
            data = client.get_service_records(
                from_date=args.from_date,
                to_date=args.to_date,
                page=args.page,
                page_size=args.page_size,
            )
            print_json(data)

        elif args.action == "forecast":
            print("Fetching service forecast...")
            data = client.get_service_forecast()
            print_json(data)

        elif args.action == "pools":
            print("Fetching asset pools...")
            data = client.get_asset_pools()
            print_json(data)

        elif args.action == "plans":
            if not args.id:
                sys.exit("--id (asset ID) is required for the 'plans' action")
            print(f"Fetching maintenance plans for asset {args.id}...")
            data = client.get_maintenance_plans(args.id)
            print_json(data)

        elif args.action == "search":
            if args.serial:
                print(f"Searching assets by serial number '{args.serial}'...")
                data = client.get_assets_by_serial(args.serial, args.page, args.page_size)
            elif args.barcode:
                print(f"Searching assets by barcode '{args.barcode}'...")
                data = client.get_assets_by_barcode(args.barcode, args.page, args.page_size)
            elif args.tag:
                print(f"Searching assets by tag '{args.tag}'...")
                data = client.get_assets_by_tag(args.tag, args.page, args.page_size)
            else:
                sys.exit("Provide --serial, --barcode, or --tag for the 'search' action")
            print_json(data)

    finally:
        client.logout()
        print("\nLogged out.")


if __name__ == "__main__":
    main()
