"""Settings, read once from the environment."""

import os
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent

SHOP_NAME = "Rational Market"
SITE_URL = os.environ.get("SITE_URL", "http://127.0.0.1:8000")  # where Stripe sends the customer back to
DATABASE_URL = os.environ.get("DATABASE_URL", f"sqlite+aiosqlite:///{(PROJECT_DIR / 'market.db').as_posix()}")

# Payments. Without a key the shop takes none. Use the test keys (sk_test_...) until you mean it.
STRIPE_SECRET_KEY = os.environ.get("STRIPE_SECRET_KEY", "")
STRIPE_WEBHOOK_SECRET = os.environ.get("STRIPE_WEBHOOK_SECRET", "")
