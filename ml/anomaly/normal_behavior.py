"""
normal_behavior — makes up the ordinary payments of an attacked account.

The history gives the drift detector something to compare an attack with. The later
payments measure false alarms: the detector should let them pass.

These payments have exactly the fields of an injected attack, so the detector can only
tell them apart by behavior. They are never published to Kafka or stored as profiles.
"""

import math
import random
import time
import uuid
from typing import Any

HISTORY_SIZE = 40
NEW_PAYMENTS = 3

_HISTORY_DAYS = 60
_DAY_MS = 86_400_000
_CURRENCIES = ["USD", "EUR", "MXN", "GBP", "BRL", "CAD"]
_EVERYDAY_CHANNELS = ["card_present", "card_not_present", "ach", "p2p"]


def simulate_account(
    account_token: str, *, now_ms: int | None = None
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """
    Return (history, new_payments) for one made-up customer.

    The customer has a home currency, two usual channels, a few regular merchants, a
    typical amount and usual hours. New payments follow the same habits as the history.
    The same account always gets the same customer.
    """
    rng = random.Random(account_token)
    now_ms = now_ms or int(time.time() * 1000)
    today_ms = now_ms - now_ms % _DAY_MS

    currency = rng.choice(_CURRENCIES)
    channels = rng.sample(_EVERYDAY_CHANNELS, 2)
    merchants = [_uuid(rng) for _ in range(rng.randint(4, 8))]
    typical_amount = rng.uniform(15, 150)
    usual_hour = rng.randint(9, 19)

    def payment(days_ago: int) -> dict[str, Any]:
        hour = min(23, max(0, round(rng.gauss(usual_hour, 2))))
        minute_ms = rng.randrange(3_600_000)
        return {
            "transaction_id": _uuid(rng),
            "account_id": account_token,
            "amount": round(rng.lognormvariate(math.log(typical_amount), 0.5), 2),
            "currency": currency,
            "merchant_id": rng.choice(merchants),
            "timestamp": today_ms - days_ago * _DAY_MS + hour * 3_600_000 + minute_ms,
            "channel": rng.choices(channels, weights=[3, 1])[0],
            # Hard Rule #3: everything made up is tagged
            "metadata": {"synthetic": "true", "origin": "red_team"},
        }

    history = [payment(rng.randint(2, _HISTORY_DAYS)) for _ in range(HISTORY_SIZE)]
    new_payments = [payment(1) for _ in range(NEW_PAYMENTS)]
    return sorted(history, key=lambda p: p["timestamp"]), new_payments


def _uuid(rng: random.Random) -> str:
    return str(uuid.UUID(int=rng.getrandbits(128), version=4))
