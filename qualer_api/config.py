import os
from dataclasses import dataclass, field
from pathlib import Path

try:
    from dotenv import load_dotenv
except ImportError:
    load_dotenv = None


@dataclass
class QualerConfig:
    """Configuration for the Qualer API client.

    Reads from environment variables by default. Optionally loads a .env file.
    You can also pass values directly to the constructor.
    """

    username: str = ""
    password: str = ""
    domain: str = ""
    base_url: str = "https://api.qualer.com"

    def __post_init__(self):
        # Try loading .env from the project root if python-dotenv is available
        if load_dotenv is not None:
            env_path = Path(__file__).resolve().parent.parent / ".env"
            if env_path.exists():
                load_dotenv(env_path)

        # Fill any blank fields from environment variables
        self.username = self.username or os.getenv("QUALER_USERNAME", "")
        self.password = self.password or os.getenv("QUALER_PASSWORD", "")
        self.domain = self.domain or os.getenv("QUALER_DOMAIN", "")
        self.base_url = self.base_url or os.getenv(
            "QUALER_API_BASE_URL", "https://api.qualer.com"
        )

    def validate(self):
        """Raise ValueError if required fields are missing."""
        missing = []
        if not self.username:
            missing.append("QUALER_USERNAME")
        if not self.password:
            missing.append("QUALER_PASSWORD")
        if not self.domain:
            missing.append("QUALER_DOMAIN")
        if missing:
            raise ValueError(
                f"Missing required Qualer configuration: {', '.join(missing)}. "
                "Set them as environment variables or in a .env file."
            )
