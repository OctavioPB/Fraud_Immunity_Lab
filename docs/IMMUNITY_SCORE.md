# Immunity Score and attack library

> Technical reference for [Fraud Immunity Lab](../README.md).

## Immunity Score

```
ImmunityScore (0–100) =
  0.40 × Detection Coverage    — % of known synthetic attack types your systems catch
+ 0.30 × False Positive Health — 1 − false positive rate on legitimate transactions
+ 0.20 × Model Freshness       — recency of behavioral profiles (stale > 30 days penalized)
+ 0.10 × Scenario Diversity    — breadth of attack categories tested in the last 30 days
```

![Score and its four components, with demo data](img/score.png)

*Demo data. An untested installation starts at 48.5, which is a default, not a result (D15 in [PLAN.md](../PLAN.md)).*

### How attack results count

After each live attack run, the detector checks every injected transaction. Each one is **caught**, **missed**, or has **no answer** because the detector failed.

- Recall is the share caught over the last 30 days, per tenant and attack type. No answer counts as missed.
- An attack type counts toward Detection Coverage when its recall is at least 90%.
- If the detector gives no answer at all, the run is stored but does not change the score.

Each attacked account also gets a simulated customer: 40 past payments with a home currency, usual channels, amounts and hours. The detector compares the attack with that history. It then checks three new ordinary payments per account; flagging one is a **false alarm**.

- The false positive rate is the share of ordinary payments flagged over the last 30 days, for the whole tenant.
- The simulated history is never stored with real profiles, and the ordinary payments are never sent to Kafka.
- Dry runs do not count.

Every decision is stored in PostgreSQL (`scenario_runs` and `scenario_outcomes`).

Current limits:

- Simulated customers are more regular than real ones, so real false alarm rates may be higher. Measuring them needs real, reviewed payments.
- Known fraud patterns exist only for the `default` tenant. For other tenants, only the behavior check can catch an attack (D16).
- Until the first scored run, the score assumes a 5% false positive rate.
- The first test of an attack type adds 1 point for diversity, even if the attack is missed.

A score above **80** is intended to mean your systems detect most known attack types, and one below **60** is intended to signal gaps a real attacker could exploit today.

The formula also has known weaknesses. For example, a detector that flags every transaction scores 70, above one that catches 89% of each attack type with no false alarms (60). Section 10 of the [thesis](thesis/Thesis.pdf) works through these cases and proposes a revision.

## Attack Scenario Library

![Coverage table by attack type, with demo data](img/scenarios.png)

The lab ships with 10 seed scenario types:

| # | Attack Type | Detection Signal |
|---|---|---|
| 01 | Card fraud (CNP) | Merchant mismatch, geo anomaly |
| 02 | Card fraud (skimming) | Rapid-fire transactions, duplicate merchant |
| 03 | Synthetic identity | Profile-less account, velocity spike |
| 04 | First-party fraud | Self-initiated dispute pattern |
| 05 | Mule account | Inbound-then-rapid-outbound flow |
| 06 | Smurfing | Small split transactions across merchants |
| 07 | Spear phishing | Login anomaly + immediate payee change |
| 08 | Credential stuffing | Device fingerprint mismatch, geo hop |
| 09 | Money laundering (layering) | Multi-hop graph pattern in Neo4j |
| 10 | Friendly fraud | Purchase + dispute timing pattern |

New scenarios are generated continuously by LLM agents and added to the library weekly.
