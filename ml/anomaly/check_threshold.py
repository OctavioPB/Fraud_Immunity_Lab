"""
check_threshold — checks the drift detector's similarity limit with real embeddings.

The detector flags a payment when its text is less similar to the customer's profile
than a fixed limit. This script measures how many ordinary payments and how many attacks
that limit flags, and suggests a better one if there is one.

    python -m ml.anomaly.check_threshold          # free: shows the size and cost
    python -m ml.anomaly.check_threshold --pay    # calls OpenAI and shows the result

Customers and attacks are made up, by the same code as the red-team runs. Nothing is
stored, and only OpenAI is contacted. The detector's other check, similarity to known
fraud patterns, is not covered.
"""

import argparse
import hashlib
import logging
import math
import os
import random
import sys
from collections.abc import Callable
from dataclasses import dataclass

import structlog
from dotenv import load_dotenv

ACCOUNTS = 100
PAYMENTS_PER_ATTACK = 40
TARGET_FALSE_ALARMS = 0.05
TARGET_RECALL = 0.90  # Hard Rule #6

_BATCH = 200
_CHARS_PER_TOKEN = 2  # low on purpose, so that the estimate is not too small
_USD_PER_TOKEN = {
    "text-embedding-3-large": 0.13 / 1_000_000,
    "text-embedding-3-small": 0.02 / 1_000_000,
}

# Takes texts, returns one vector per text
Embed = Callable[[list[str]], list[list[float]]]


@dataclass
class Sample:
    """Texts to compare. Each payment comes with the number of its account."""

    profiles: list[str]
    ordinary: list[tuple[int, str]]
    attacks: dict[str, list[tuple[int, str]]]

    def texts(self) -> list[str]:
        payments = [*self.ordinary, *(p for ps in self.attacks.values() for p in ps)]
        return [*self.profiles, *(text for _, text in payments)]


@dataclass
class Scores:
    """Similarity of each payment to a profile. Lower means more unusual."""

    ordinary: list[float]  # in account order
    other_customer: list[float]  # the same payments, with another customer's profile
    attacks: dict[str, list[float]]


def build_sample() -> Sample:
    """Make up the customers and attacks, with the texts the detector would embed."""
    from ml.anomaly.anomaly_pipeline import _build_transaction_text
    from ml.anomaly.normal_behavior import simulate_account
    from ml.embeddings.pii_tokenizer import PIITokenizer
    from ml.embeddings.profile_builder import ProfileBuilder
    from red_team.dags.shared.kafka_injector import (
        _ATTACK_TYPE_TO_EVENTS,
        inject_scenario,
    )

    random.seed(0)
    # The accounts are made up, so the private token secret is not needed
    tokenizer = PIITokenizer(secret=os.urandom(32))

    profiles: list[str] = []
    ordinary: list[tuple[int, str]] = []
    for i in range(ACCOUNTS):
        token = f"tok_{hashlib.sha256(str(i).encode()).hexdigest()[:32]}"
        history, new_payments = simulate_account(token)
        stats = ProfileBuilder.compute_behavioral_stats(history)
        profiles.append(tokenizer.build_embedding_text(token, stats))
        ordinary += [(i, _build_transaction_text(p)) for p in new_payments]

    attacks: dict[str, list[tuple[int, str]]] = {}
    for attack_type in _ATTACK_TYPE_TO_EVENTS:
        events: list[dict] = []
        while len(events) < PAYMENTS_PER_ATTACK:
            scenario = {"attack_type": attack_type}
            # dry_run: builds the events without sending them to Kafka
            events += inject_scenario("check", scenario, dry_run=True).transactions
        attacks[attack_type] = [
            (i % ACCOUNTS, _build_transaction_text(e))
            for i, e in enumerate(events[:PAYMENTS_PER_ATTACK])
        ]
    return Sample(profiles, ordinary, attacks)


def score_sample(sample: Sample, embed: Embed) -> Scores:
    """Compare each payment with a profile, as the detector does."""
    from ml.anomaly.drift_detector import DriftDetector

    texts = list(dict.fromkeys(sample.texts()))
    vectors = dict(zip(texts, embed(texts), strict=True))

    def similarity(account: int, text: str) -> float:
        profile = sample.profiles[account % len(sample.profiles)]
        return DriftDetector.cosine_similarity(vectors[text], vectors[profile])

    return Scores(
        ordinary=[similarity(i, text) for i, text in sample.ordinary],
        other_customer=[similarity(i + 1, text) for i, text in sample.ordinary],
        attacks={
            attack_type: [similarity(i, text) for i, text in payments]
            for attack_type, payments in sample.attacks.items()
        },
    )


def flagged_share(scores: list[float], limit: float) -> float:
    return sum(s < limit for s in scores) / len(scores)


def suggest_limit(ordinary: list[float]) -> float:
    """The highest limit that keeps false alarms on these payments within the target."""
    allowed = int(TARGET_FALSE_ALARMS * len(ordinary))
    return math.floor(sorted(ordinary)[allowed] * 1000) / 1000


def separation(ordinary: list[float], attacks: list[float]) -> float:
    """How often a random attack looks more unusual than a random ordinary payment."""
    wins = sum((a < o) + (a == o) / 2 for a in attacks for o in ordinary)
    return wins / (len(attacks) * len(ordinary))


def report(scores: Scores, current: float) -> str:
    # Choose the limit on half of the accounts and measure it on the others.
    # Otherwise it would look better than it is.
    half = len(scores.ordinary) // 2
    chosen_on, held_out = scores.ordinary[:half], scores.ordinary[half:]
    suggested = suggest_limit(chosen_on)

    def row(name: str, now: float, then: float, extra: str = "") -> str:
        return f"{name:<22}{now:>14.0%}{then:>16.0%}{extra:>13}"

    def middle(values: list[float]) -> str:
        ordered = sorted(values)
        n = len(ordered)
        low, mid, high = ordered[n // 20], ordered[n // 2], ordered[-1 - n // 20]
        return f"{mid:.3f}  (90% are between {low:.3f} and {high:.3f})"

    all_attacks = [s for values in scores.attacks.values() for s in values]
    lines = [
        "Similarity to the customer's profile (middle value)",
        f"  ordinary payments     {middle(scores.ordinary)}",
        f"  attacks               {middle(all_attacks)}",
        f"  another customer      {middle(scores.other_customer)}",
        "",
        "Share of payments flagged",
        f"{'':<22}{f'now ({current:.3f})':>14}{f'limit {suggested:.3f}':>16}"
        f"{'separation':>13}",
        row(
            "ordinary payments",
            flagged_share(held_out, current),
            flagged_share(held_out, suggested),
        ),
    ]
    missed_now, missed_then = [], []
    for attack_type, values in scores.attacks.items():
        now, then = flagged_share(values, current), flagged_share(values, suggested)
        lines.append(
            row(attack_type, now, then, f"{separation(scores.ordinary, values):.2f}")
        )
        if now < TARGET_RECALL:
            missed_now.append(attack_type)
        if then < TARGET_RECALL:
            missed_then.append(attack_type)
    lines += [
        "",
        "Separation: 1.00 = attacks always look more unusual, 0.50 = no better than",
        "chance. No limit can help an attack type that is close to 0.50.",
        "",
    ]

    if flagged_share(held_out, current) <= TARGET_FALSE_ALARMS and not missed_now:
        lines.append(f"RESULT: the current limit, {current:.3f}, works. Keep it.")
    elif not missed_then:
        lines.append(
            f"RESULT: {suggested:.3f} works better. To use it, set "
            f"DRIFT_THRESHOLD_DEFAULT={suggested:.3f} in .env and restart the stack."
        )
    else:
        lines.append(
            f"RESULT: no limit works. At {suggested:.3f}, which keeps false alarms "
            f"near {TARGET_FALSE_ALARMS:.0%}, fewer than {TARGET_RECALL:.0%} are "
            f"caught of: {', '.join(missed_then)}. "
            "The comparison itself needs to change."
        )
    lines.append("These customers are made up. Check again with real payments.")
    return "\n".join(lines)


def _openai_embed(model: str, api_key: str) -> tuple[Embed, Callable[[], int]]:
    """Return a function that embeds texts, and one that tells the tokens used."""
    from openai import OpenAI

    client = OpenAI(api_key=api_key, timeout=30)
    used = 0

    def embed(texts: list[str]) -> list[list[float]]:
        nonlocal used
        vectors: list[list[float]] = []
        for start in range(0, len(texts), _BATCH):
            batch = texts[start : start + _BATCH]
            response = client.embeddings.create(model=model, input=batch)
            used += response.usage.total_tokens
            vectors += [d.embedding for d in response.data]
        return vectors

    return embed, lambda: used


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m ml.anomaly.check_threshold",
        description="Check the drift detector's similarity limit with real embeddings.",
    )
    parser.add_argument("--pay", action="store_true", help="make the paid OpenAI calls")
    pay = parser.parse_args(argv).pay

    # The detector reads its settings on import, so load .env first
    load_dotenv()
    structlog.configure(
        wrapper_class=structlog.make_filtering_bound_logger(logging.WARNING)
    )
    from ml.anomaly.anomaly_pipeline import _OPENAI_MODEL
    from ml.anomaly.drift_detector import DriftDetector

    def cost(tokens: int) -> str:
        price = _USD_PER_TOKEN.get(_OPENAI_MODEL)
        return "unknown cost" if price is None else f"${tokens * price:.4f}"

    sample = build_sample()
    texts = sample.texts()
    estimate = sum(map(len, texts)) // _CHARS_PER_TOKEN
    print(
        f"{len(texts)} short texts for {_OPENAI_MODEL}: "
        f"at most about {estimate:,} tokens, {cost(estimate)}"
    )
    if not pay:
        print("Nothing was sent. Add --pay to run the check.")
        return 0

    api_key = os.getenv("OPENAI_API_KEY", "").strip()
    if not api_key:
        print("OPENAI_API_KEY is not set. Add it to .env first.", file=sys.stderr)
        return 1

    from openai import OpenAIError

    embed, tokens_used = _openai_embed(_OPENAI_MODEL, api_key)
    try:
        scores = score_sample(sample, embed)
    except OpenAIError as exc:
        # Not the message: for a wrong key, it repeats part of the key
        print(f"OpenAI refused or failed: {type(exc).__name__}", file=sys.stderr)
        return 1
    print(f"Used {tokens_used():,} tokens, {cost(tokens_used())}\n")
    print(report(scores, DriftDetector.get_threshold(None)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
