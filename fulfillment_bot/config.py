"""
Configuration management for the fulfillment bot.
Loads from a YAML file and/or environment variables.
"""

import os
import yaml
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class AmazonConfig:
    refresh_token: str = ""
    lwa_app_id: str = ""
    lwa_client_secret: str = ""
    aws_access_key: str = ""
    aws_secret_key: str = ""
    role_arn: str = ""
    marketplace_id: str = "ATVPDKIKX0DER"  # US marketplace default
    region: str = "us-east-1"

    # Sales trend thresholds
    # Products selling faster than this (units/day) are considered "trending"
    trending_velocity_threshold: float = 5.0
    # Minimum days of history to consider for trend calculation
    min_history_days: int = 30
    # Look-back window for recent velocity comparison (days)
    recent_window_days: int = 7
    # Reorder when stock falls below this many days of supply
    reorder_days_of_supply: int = 14


@dataclass
class AlibabaConfig:
    app_key: str = ""
    app_secret: str = ""
    access_token: str = ""
    # If True, submit real orders; if False, log orders but do not submit
    dry_run: bool = True
    # Default currency for purchase comparisons
    currency: str = "USD"
    # Maximum unit price willing to pay (as multiple of Amazon selling price)
    max_cost_ratio: float = 0.35
    # Preferred minimum order quantity ceiling — skip suppliers above this MOQ
    max_moq: int = 500


@dataclass
class BotConfig:
    amazon: AmazonConfig = field(default_factory=AmazonConfig)
    alibaba: AlibabaConfig = field(default_factory=AlibabaConfig)
    # How many top trending products to source per run
    top_n_products: int = 10
    log_level: str = "INFO"
    log_file: Optional[str] = "fulfillment_bot.log"


def _merge_env(cfg: BotConfig) -> None:
    """Override config values from environment variables (12-factor style)."""
    env_map = {
        # Amazon
        "AMAZON_REFRESH_TOKEN": ("amazon", "refresh_token"),
        "AMAZON_LWA_APP_ID": ("amazon", "lwa_app_id"),
        "AMAZON_LWA_CLIENT_SECRET": ("amazon", "lwa_client_secret"),
        "AMAZON_AWS_ACCESS_KEY": ("amazon", "aws_access_key"),
        "AMAZON_AWS_SECRET_KEY": ("amazon", "aws_secret_key"),
        "AMAZON_ROLE_ARN": ("amazon", "role_arn"),
        "AMAZON_MARKETPLACE_ID": ("amazon", "marketplace_id"),
        "AMAZON_REGION": ("amazon", "region"),
        # Alibaba
        "ALIBABA_APP_KEY": ("alibaba", "app_key"),
        "ALIBABA_APP_SECRET": ("alibaba", "app_secret"),
        "ALIBABA_ACCESS_TOKEN": ("alibaba", "access_token"),
    }
    for env_key, (section, attr) in env_map.items():
        value = os.environ.get(env_key)
        if value:
            setattr(getattr(cfg, section), attr, value)

    if os.environ.get("ALIBABA_DRY_RUN", "").lower() in ("false", "0"):
        cfg.alibaba.dry_run = False


def load_config(path: Optional[str] = None) -> BotConfig:
    """
    Load BotConfig from a YAML file (optional) and merge environment variables.

    Args:
        path: Path to a YAML config file.  If None, only env vars are used.

    Returns:
        A fully populated BotConfig instance.
    """
    cfg = BotConfig()

    if path and os.path.exists(path):
        with open(path) as f:
            data = yaml.safe_load(f) or {}

        amazon_data = data.get("amazon", {})
        for k, v in amazon_data.items():
            if hasattr(cfg.amazon, k):
                setattr(cfg.amazon, k, v)

        alibaba_data = data.get("alibaba", {})
        for k, v in alibaba_data.items():
            if hasattr(cfg.alibaba, k):
                setattr(cfg.alibaba, k, v)

        for k, v in data.items():
            if k not in ("amazon", "alibaba") and hasattr(cfg, k):
                setattr(cfg, k, v)

    _merge_env(cfg)
    return cfg
