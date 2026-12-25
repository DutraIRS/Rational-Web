"""The rules: search, checkout, payments and orders. Also a JSON API (see /api/docs)."""

from .payments import payments
from .seed import seed_catalog
from .shop import ShopService

__all__ = ["ShopService", "payments", "seed_catalog"]
