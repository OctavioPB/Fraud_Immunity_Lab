# Research: techniques to strengthen the product

> Research notes for [Fraud Immunity Lab](../README.md), December 2026. Proposals only: nothing here is built yet.

## Summary

The strongest position for this product is **independent, statistically defensible proof of what a fraud detection system catches**. Many vendors sell detection. Few sell evidence that detection works.

Three conclusions follow:

1. **Fix the measurement first.** Today the results of simulated attacks do not reach the Immunity Score, and the lab tests its own detector instead of the customer's. Every other idea depends on closing these two gaps.
2. **Then make the number defensible.** Confidence intervals, a guaranteed false alarm rate and a money figure use well-established mathematics and need little infrastructure.
3. **Then make the tests harder to pass.** Adaptive scenarios, realistic money-flow patterns and coverage of authorized payment scams are the most useful new features.

### Recommended order

Value and effort are judgments made for this document, not measurements.

| # | Proposal | Field | Value | Effort | Depends on |
|---|---|---|---|---|---|
| 1 | [Connect attack results to the score](#1-connect-attack-results-to-the-score) | Engineering | Critical | S | – |
| 2 | [Test the customer's own detector](#2-test-the-customers-own-detector) | Engineering | Critical | M | 1 |
| 3 | [Confidence intervals on every result](#3-confidence-intervals-on-every-result) | Math | High | S | 1 |
| 4 | [Coverage mapped to MITRE F3](#4-coverage-mapped-to-mitre-f3) | Engineering | High | S | – |
| 5 | [Expected loss in money](#5-expected-loss-in-money) | Math | High | M | 1, 3 |
| 6 | [Realistic money-flow patterns](#6-realistic-money-flow-patterns) | Engineering | High | M | 1 |
| 7 | [Adaptive scenarios and evasion cost](#7-adaptive-scenarios-and-evasion-cost) | AI | High | L | 2, 3 |
| 8 | [Guaranteed false alarm rate](#8-guaranteed-false-alarm-rate) | Math | High | S | 2 |
| 9 | [Authorized payment scam scenarios](#9-authorized-payment-scam-scenarios) | AI | High | M | 4 |
| 10 | [Validation evidence pack](#10-validation-evidence-pack) | Engineering | High | M | 1, 3 |
| 11 | [Better baseline detector](#11-better-baseline-detector) | AI | Medium | M | 1 |
| 12 | [Diverse scenario generation](#12-diverse-scenario-generation) | AI | Medium | M | 4 |
| 13 | [Realism score for synthetic data](#13-realism-score-for-synthetic-data) | Math | Medium | S | 6 |
| 14 | [Gap diagnosis and fix suggestions](#14-gap-diagnosis-and-fix-suggestions) | AI | Medium | M | 2, 7 |

## What the code does today

These findings come from reading the repository. Items marked *(executed)* were also confirmed by running the code. The graph query findings were not run against a live Neo4j.

| Finding | Where | Consequence |
|---|---|---|
| `record_scenario_run()` has no callers. Only the admin demo seeder creates recall values. | [score_calculator.py](../api/services/score_calculator.py), [admin.py](../api/routers/admin.py) | Real test runs do not change the score |
| The evaluation step sets the attack type to `unknown`, uses an empty transaction pattern and invents five new accounts. | [attack_orchestrator.py](../red_team/dags/attack_orchestrator.py) | It does not evaluate the events that were injected |
| Those five accounts have no profile, so the behavior-drift check cannot fire. | [drift_detector.py](../ml/anomaly/drift_detector.py) | Only half of the detector is tested |
| The reference fraud profiles are fixed examples of $500 online card payments. The evaluation defaults to the same amount and channel. | [profile_refresh_dag.py](../red_team/dags/profile_refresh_dag.py), [anomaly_pipeline.py](../ml/anomaly/anomaly_pipeline.py) | The test resembles its own answer key |
| The evaluated merchant name contains the attack type, and that name is embedded. | [anomaly_pipeline.py](../ml/anomaly/anomaly_pipeline.py) | The label can leak into the detector's input |
| Retraining decisions use random recall and false alarm numbers. | [model_retraining_trigger.py](../red_team/dags/model_retraining_trigger.py) | Retraining alerts have no meaning yet |
| With every signal at maximum, a non-synthetic ring scores 0.80. The alert threshold is 0.85. *(executed)* | [community_detection.py](../ml/graph/community_detection.py) | **A real fraud ring can never raise a high-risk alert** |
| Injected transactions never set a receiving account, so each one goes to a new random merchant. | [synthetic_producer.py](../ingestion/producers/synthetic_producer.py), [graph_ingestion.py](../ml/graph/graph_ingestion.py) | Laundering chains never form in the graph |
| Ring signals appear to come back empty when no member has login or device data. | [cluster_signals.cypher](../ml/graph/queries/cluster_signals.cypher) | Payment-only rings would be missed |
| The graph projection filters by date with `relationshipFilter`, which Neo4j documents for [`gds.graph.filter`](https://neo4j.com/docs/graph-data-science/current/management-ops/graph-creation/graph-filter/). | [louvain_project.cypher](../ml/graph/queries/louvain_project.cypher) | The date window may fail; needs a live test |
| With no tests and no profiles, the score is 48.5 out of 100. *(executed)* | [score_calculator.py](../api/services/score_calculator.py) | "Not tested" looks like "average" |

The last row is a design issue as well as a bug. A false alarm rate of 5% costs only 1.5 points, while missing profiles earn the full 20 freshness points.

## Stage A: make the measurement true

### 1. Connect attack results to the score

**Idea.** Give every injected event a `scenario_id` and an expected outcome, then join it to the detector's decision. Record a hit, a miss or "no answer in time".

**How it fits.** The `detection_results` Kafka topic already exists but nothing reads it. Add a consumer that:

- joins decisions to injected events by `transaction_id`;
- counts hits and misses per tenant, attack type and scenario;
- calls `record_scenario_run()` with counts, not only a ratio;
- measures false alarms on untagged traffic.

**Also fix here:** remove the synthetic flag from the ring risk formula, remove the attack type from embedded text, and show "Not tested" in place of a default score.

The synthetic tag must stay on every record (Hard Rule 3). It should be visible to the audit and scoring layers, and hidden from the detector's features.

**Done when** an end-to-end test shows that a missed scenario lowers the score and a caught one raises it.

### 2. Test the customer's own detector

**Idea.** The README promises to test "your detection system". The evaluation currently calls the lab's internal detector. A small adapter layer closes that gap.

| Adapter | How it works | Best for |
|---|---|---|
| API | Send an event, read the decision | Real-time scoring engines |
| Kafka or webhook | Publish events, receive decisions later | Streaming systems |
| Batch file | Export tagged events, import the alert file | Transaction monitoring, first pilots |

Start with batch files. They need no production integration, which makes a first pilot much easier to approve. Keep the internal detector as a reference baseline.

**Safety.** Run against staging or shadow environments, with a written authorization per target. Synthetic records must never reach settlement, customer notifications or regulatory reporting.

**Value.** This turns a demo into a vendor-neutral product, and lets a customer compare two vendors or two model versions on the same tests.

### 3. Confidence intervals on every result

**Idea.** A recall figure means little without its sample size. Five hits out of five looks perfect, yet the 95% Wilson interval is 57% to 100%. A detector that truly catches 80% passes a five-out-of-five test 33% of the time.

Tests needed to claim "at least 90% recall" with 95% confidence (exact one-sided binomial test):

| Misses allowed | Tests needed |
|---|---|
| 0 | 29 |
| 1 | 46 |
| 2 | 61 |
| 3 | 76 |
| 5 | 103 |

These figures assume independent tests. Variations of one scenario are correlated, so resample by scenario (a cluster bootstrap) when reporting them.

**How it fits.** Store hits and trials in Redis and PostgreSQL. Use the lower confidence bound to decide whether Hard Rule 6 (90% recall) is met. Show the interval beside the score.

**Next step.** Assign more tests to attack types whose intervals still cross 90%. This spends the AI budget where uncertainty is highest.

## Stage B: make the number valuable

### 4. Coverage mapped to MITRE F3

**Idea.** In April 2026 MITRE released the [Fight Fraud Framework (F3)](https://ctid.mitre.org/blog/2026/04/09/fraud-fighters-unite-with-mitre-f3/), a shared vocabulary for fraud techniques modeled on ATT&CK. The [data](https://github.com/center-for-threat-informed-defense/fight-fraud-framework) is available as STIX and JSON under the Apache 2.0 license. Version 1.3 contains 8 tactics and 153 techniques, of which 64 are sub-techniques.

An initial mapping of the current library:

| Lab attack type | F3 techniques |
|---|---|
| Phishing | F1069 |
| Credential stuffing | T1110.004 |
| Account takeover | F1006, F1005 |
| Card fraud | F1012 (testing), F1011 and F1019 (card copying), F1028 |
| Synthetic identity | F1065, F1021 |
| Mule account | F1049, F1067 |
| Smurfing | F1045 |
| Friendly fraud | F1024 |
| Money laundering | Partial: F1047, F1018 |
| First-party fraud | Partial: F1024, F1015 |

**How it fits.** Add an `f3_techniques` list to the [scenario schema](../red_team/scenarios/schema.py) and show a coverage matrix in the dashboard. Pin the F3 version, because techniques are still being added.

**Value.** "We tested 41 of 90 relevant techniques" (illustrative) is clearer to a fraud team than "10 of 10 types", a list the lab wrote itself. F3 is thin on laundering, so keep a separate list of money-laundering patterns.

### 5. Expected loss in money

**Idea.** Translate detection gaps into an annual figure:

```
Expected loss = Σ over attack types ( attempts per year × average loss × (1 − recall) × (1 − recovery rate) )
```

Replace each input with a range and run a Monte Carlo simulation. Report a median and a 90% range, never a single number. Add the cost of false alarms: reviews, customer friction and lost sales.

**Evidence.** Fraud errors have different costs per transaction. [Höppner et al.](https://arxiv.org/abs/2005.02488) train models on those costs directly, and [Bahnsen et al.](https://arxiv.org/abs/1505.04637) measure models by savings.

**How it fits.** A calculator in the API with per-tenant inputs, and a "largest gaps by money" list in the weekly report. Recall comes from proposal 3 with its uncertainty.

**Caution.** The result is only as good as the customer's attempt and loss figures. Show those assumptions next to the number.

**Base rates matter too.** With 1 fraud in 1,000 transactions and 90% recall, a 2% false alarm rate produces about 22 false alarms for each real one. The [customer guide](CUSTOMER_GUIDE.md) currently marks anything below 2% as green. Report *false alarms per fraud caught* as well.

### 8. Guaranteed false alarm rate

**Idea.** Alert thresholds are fixed at 0.85 and 0.90. Conformal calibration sets them from recent legitimate traffic so that the expected false alarm rate stays at or below a chosen level, such as 1%. It works with any detector and assumes no particular score distribution.

**Evidence.** [Learn then Test](https://arxiv.org/abs/2110.01052) provides finite-sample risk guarantees, with false alarm control for outlier detection as one application. [Conformal Risk Control](https://arxiv.org/abs/2208.02814) covers related cases.

**How it fits.** Replace the constants in [drift_detector.py](../ml/anomaly/drift_detector.py) with thresholds calibrated per segment. For customers, offer a "recommended threshold" report that shows recall at 0.1%, 0.5% and 1% false alarms.

**Limit.** The guarantee requires future traffic to resemble the calibration sample. Fraud data drifts, so recalibrate on a schedule and monitor the actual rate. Undetected fraud in the "legitimate" sample also weakens it.

### 10. Validation evidence pack

**Idea.** Export a signed report that a risk or audit team can use: what was tested, sample sizes, intervals, gaps, model version and full audit trail.

**Why now:**

- **United States.** [SR 26-2](https://www.federalreserve.gov/supervisionreg/srletters/SR2602.htm) replaced SR 11-7 in April 2026. It describes effective challenge, outcomes analysis and ongoing monitoring, and calls validation of vendor products "an important element". It is most relevant to banks above $30 billion in assets. The [OCC notes](https://www.occ.gov/news-issuances/bulletins/2026/bulletin-2026-13.html) that it sets no enforceable standards.
- **United Kingdom.** Banks reimburse victims of authorized payment scams up to £85,000 per claim, with the cost [split 50:50](https://bratby.law/app-fraud-reimbursement-review/) between sending and receiving firms. Missed mule accounts now cost the receiving bank money.
- **European Union.** Commentators report that the Payment Services Regulation was [approved in December 2026](https://fintechly.com/policy/psd3-psr-adopted-what-payment-firms-must-do/) and that its fraud rules will apply from [late 2028](https://www.fintechweekly.com/magazine/articles/psd3-psr-final-vote-fraud-liability-timeline-2026). Check the Official Journal for final dates.

**How it fits.** Extend the existing weekly report. Hash each audit record together with the previous one, so that any later change is visible.

**Caution.** Sell this as supporting evidence. It is not a compliance certificate, and synthetic tests complement back-testing on real outcomes. SR 26-2 also excludes generative AI from its scope, so a bank will apply its own controls to the AI agents.

## Stage C: make the tests harder

### 6. Realistic money-flow patterns

**Idea.** Generate laundering as a graph with real structure, in place of isolated payments: fan-out, fan-in, cycles, scatter-gather, layered chains and mule networks, mixed into normal background activity.

**Evidence.**

- [AMLworld](https://arxiv.org/abs/2306.16424) (NeurIPS 2023) simulates placement, layering and integration with complete labels.
- [AMLgentex](https://arxiv.org/abs/2506.13989) is an open-source simulator and benchmark suite. Check its license before use.
- [SynthAML](https://www.nature.com/articles/s41597-023-02569-2) is tuned to a Danish bank's real alerts.

**How it fits.** The laundering agent already describes an `account_chain`, but the injector ignores it. Add a compiler that turns each scenario into accounts, transfers, amounts and delays, and sets `receiver_account_id`. Let the AI model propose the plan, and let ordinary code create the events. This is cheaper, repeatable and easier to audit.

**Include harmless look-alikes.** Payroll, rent collection and marketplace payouts have similar shapes. Without them, false alarms cannot be measured fairly.

### 7. Adaptive scenarios and evasion cost

**Idea.** Real criminals adjust after a blocked attempt. Let a scenario do the same within a limited number of tries, using only the accept or decline response. Then report:

- **Recall after adaptation**: how many attacks are still caught after 10 or 100 tries.
- **Evasion cost**: the smallest change that avoids detection, such as a 30% lower amount or a two-day delay.
- **Value retained**: how much money the attack can still move after those changes.

The third metric is the most useful. An evasion that leaves nothing to steal is a success for the defense.

**Evidence.** [FRAUD-RLA](https://arxiv.org/abs/2502.02290) uses reinforcement learning to craft card transactions that a classifier accepts. Results were strong against a neural network and mixed against random forests. The authors tested in laboratory conditions and say the method is not an immediate threat to real systems.

**How it fits.** Start with random search and Bayesian optimization over amount, timing, channel and number of accounts. They are simpler than reinforcement learning and set the baseline it would have to beat.

**Safety.** This is the most sensitive proposal. Restrict it to authorized, non-production targets, cap the number of tries, keep the kill switch in the loop, and give customers the weakness and its fix without a reusable evasion recipe.

### 9. Authorized payment scam scenarios

**Idea.** In an authorized push payment (APP) scam, the real customer is manipulated into sending the money. The device, location and password are all correct, so checks for account takeover see nothing wrong. The current library has no such scenario.

Proposed first set, with F3 references:

| Scenario | F3 | Signals worth testing |
|---|---|---|
| Bank or police impersonation | F1032 | New payee, active call, unusual urgency |
| Romance or investment scam | F1061 | Growing payments to one new payee |
| Invoice redirection | F1036, F1005.006 | Known supplier, changed account |
| Remote access scam | T1219 | Remote-control session during payment |
| Receiving mule | F1049 | Money in, then quickly out |

**How it fits.** Add an `app_scam` attack type and new event fields: payee age, payee-name check result, active call and remote-access flags. Test both the sending and receiving side.

**Later: payments by AI agents.** Shopping agents break signals that assume a human is present. Researchers already describe [attacks on Google's agent payment protocol](https://arxiv.org/abs/2609.11757). Standards are still moving, so begin with one or two exploratory scenarios.

### 12. Diverse scenario generation

**Idea.** Asking a model for "a new variation" tends to give similar answers. Quality-diversity search keeps a grid, for example *F3 technique × channel × speed*, and stores the hardest valid scenario found for each cell. Empty cells show what is untested.

**Evidence.** [Rainbow Teaming](https://arxiv.org/abs/2402.16822) applies this to AI safety tests and reports attack success above 90% on the models it tested. Applying it to fraud scenarios is our extension, not an established result.

**How it fits.** Extend [scenario_generator.py](../red_team/dags/scenario_generator.py), which now covers three attack types. Reject near-duplicates by comparing generated event features. Replace the Scenario Diversity component with the share of grid cells tested.

### 13. Realism score for synthetic data

**Idea.** "Your fraud is not realistic" will be the first objection from any bank. Answer it with a number: train a classifier to separate synthetic *legitimate* activity from real legitimate activity. An AUC near 0.5 means it cannot tell them apart, and near 1.0 means the data is easy to spot.

**Evidence.** The classifier two-sample test is a common realism measure for synthetic tables, for example in [TabSCM](https://arxiv.org/abs/2604.22337). Papers define the score differently, so publish the definition with it.

**How it fits.** Run it inside the customer's environment, so real data never leaves. Also compare amounts, time gaps and graph shape. Realism of *fraud* is harder to prove, because confirmed cases are few and biased toward what was caught. Add expert review there.

## Stage D: improve detection and guidance

### 11. Better baseline detector

The internal detector turns each payment into a sentence and compares text embeddings. Three concerns:

- It compares one transaction with a profile summary. These are different kinds of text, so similarity may be low even for normal behavior.
- Embeddings represent numbers poorly. A [NICE Actimize case study](https://www.zenml.io/llmops-database/leveraging-vector-embeddings-for-financial-fraud-detection.md) names this as a recurring challenge.
- Every payment requires an external API call, which adds cost, delay and a data-sharing question.

**Recommended path:**

1. **Gradient boosting on numeric features**: amount against personal history, speed, new payee, device age, hour. It is fast, explainable and a strong standard for tabular data.
2. **Add graph features.** IBM's [Graph Feature Preprocessor](https://arxiv.org/abs/2402.08593) finds cycles and scatter-gather patterns in real time. Its authors report up to 36% better F1 than graph neural networks on laundering data.
3. **Replace Louvain with Leiden.** [Traag et al.](https://arxiv.org/abs/1810.08473) found up to 25% of Louvain communities badly connected. Leiden guarantees connected ones and is [available in Neo4j GDS](https://neo4j.com/docs/graph-data-science/current/algorithms/leiden/). Weight links by amount.
4. **Consider graph neural networks last.** [Multi-GNN](https://arxiv.org/abs/2306.11586) reports gains on laundering data, at the price of more complexity and less explainability.

Keep embeddings for text: scam messages, case notes and scenario similarity.

### 14. Gap diagnosis and fix suggestions

**Idea.** After a miss, explain it and propose a fix: which signal was absent, the smallest change that would have caught it, and a candidate rule with its measured cost in false alarms.

**How it fits.** Use feature attributions and counterfactuals for the diagnosis, and a language model only to write it up. Test every suggested rule on held-out scenarios and legitimate traffic before showing it. A person approves any change.

**Value.** It closes the loop: *test → find gap → propose fix → test again*. Customers pay to improve the score, not only to see it.

Keep a **sealed test set** of scenarios that never enters training or rule tuning. Otherwise the score rises because the detector memorized the exam.

## A revised Immunity Score

A proposal to discuss after stage A:

| Today | Problem | Proposed |
|---|---|---|
| Detection: share of types at 90% recall or more | 89% and 0% count the same | Lower confidence bound of recall, weighted by expected loss |
| False alarms: 1 − rate | 5% costs only 1.5 points | Score against the customer's own target rate |
| Freshness: profile age | Measures upkeep, not protection | Move to a health indicator |
| Diversity: types tested | The list is self-defined | F3 techniques tested, plus recall after adaptation |

Show **test completeness** beside the score, and hide the score until a minimum number of tests exists. Version the formula, so past results stay comparable.

## Competitive position

This was a light scan, not a full market study. Searches for vendors of synthetic money-laundering tests returned mostly academic and open-source work, so competitors may be missing here.

| Alternative | What it does | Where this product can differ |
|---|---|---|
| [Mastercard Threat Scan](https://newsroom.mastercard.com/news/press/2019/october/mastercard-launches-threat-scan-to-assess-bank-fraud-exposure/) (2019) | Simulates known fraud tactics on card authorization | All payment types, laundering and account takeover; not tied to a card network. Current status not confirmed |
| [KPMG adversarial testing](https://kpmg.com/us/en/articles/2024/adversarial-testing-simulate-fraud.html) | Consulting-led fraud scenario tests | Continuous, repeatable and comparable over time |
| Breach and attack simulation tools | Test cybersecurity controls | Test fraud decisions and money movement |
| Open datasets and simulators | Labeled data for research | Connects to a live detector and produces evidence |

**Suggested message:** *"Know what your fraud detection misses, how sure you can be, and what it could cost."*

The lasting advantages are the scenario library, tests that customers can repeat on every model change, and in time anonymous benchmarks between institutions.

## Considered and not recommended now

| Technique | Reason to wait |
|---|---|
| Building a payments foundation model | Revolut's reportedly used [24 billion events](https://arxiv.org/abs/2612.06555). Test such models; do not build one |
| Federated learning across banks | Needs several live customers first. [Project Aikya](https://www.jpmorgan.com/payments/newsroom/project-aikya-federated-learning-fraud-detection) shows interest. Sharing anonymous scores is a simpler start |
| Game theory for alert review | [Audit games](https://arxiv.org/abs/1801.07215) fit the problem but need customer workload data |
| Reinforcement learning as a first step | Simple search must be beaten first |
| Automatic blocking or rule deployment | Too much risk for a testing product. Keep a person in control |

## First steps

1. **Close the loop (1).** Join results to injected events, then fix the ring threshold and the label leaks.
2. **Report counts and intervals (3), and map to F3 (4).** Both are small and visible in a demo.
3. **Build the batch file adapter (2)** and run one pilot on a customer's staging system.
4. **Compile graph scenarios (6)** and add two payment scam scenarios (9).
5. **Decide on the revised score** using pilot results.

**Questions for the pilot:** Would a fraud team act on a gap found with synthetic data? Who owns the budget: fraud, model risk or security? Is the money figure more persuasive than the score?

## About the sources

- Read directly: SR 26-2 with its attachment, the OCC bulletin, the MITRE F3 announcement and dataset, and the KPMG page. FRAUD-RLA was read in part.
- Other papers were reviewed through search results and abstracts. Their performance figures are the authors' own claims, usually on synthetic or public data.
- UK and EU regulatory details come from legal and trade commentary. Confirm them with counsel before using them in sales material.
- Sample sizes, intervals and false alarm ratios were calculated for this document.
