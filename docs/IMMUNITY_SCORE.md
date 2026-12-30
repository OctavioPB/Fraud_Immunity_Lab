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

*Demo data. In a real installation, results from attack runs do not reach the score yet, so it stays near 48.5 (D8 in [PLAN.md](../PLAN.md)).*

Once results are connected, a score above **80** is intended to mean your systems detect most known attack types, and one below **60** to signal gaps a real attacker could exploit today.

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
