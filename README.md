# Fraud Immunity Lab

> **Test your fraud defenses with simulated attacks, before a real criminal does.**

[![CI](https://github.com/OctavioPB/Fraud_Immunity_Lab/actions/workflows/ci.yml/badge.svg?branch=master)](https://github.com/OctavioPB/Fraud_Immunity_Lab/actions/workflows/ci.yml)
![Status: Prototype](https://img.shields.io/badge/status-Prototype-C8982A?style=flat-square)
![Python 3.11+](https://img.shields.io/badge/Python%203.11%2B-003366?style=flat-square)
![FastAPI](https://img.shields.io/badge/FastAPI-003366?style=flat-square)
![Next.js](https://img.shields.io/badge/Next.js-003366?style=flat-square)
![Kafka](https://img.shields.io/badge/Kafka-003366?style=flat-square)
![Airflow](https://img.shields.io/badge/Airflow-003366?style=flat-square)
![Neo4j](https://img.shields.io/badge/Neo4j-003366?style=flat-square)
![License: Proprietary](https://img.shields.io/badge/license-Proprietary-555555?style=flat-square)

Fraud Immunity Lab generates synthetic fraud scenarios, sends them through your detection system and measures how many are caught. The result is one number that anyone can follow: the Immunity Score.

![Dashboard with the Immunity Score, its trend and its components](docs/img/dashboard.png)

*Every value in these screenshots is demo data. None of it is a measured result.*

## The problem

Financial institutions usually discover gaps in fraud detection after losing money. Metrics such as chargebacks describe the past. They say nothing about the attack that would succeed next week.

## What it does

| Feature | What it gives you |
|---|---|
| **Immunity Score** | 0–100, combining detection, false alarms, how recent the profiles are and the variety of tests |
| **Attack library** | Ten starting scenarios, including card fraud, mule accounts, phishing and money laundering |
| **New scenarios** | AI agents extend the library with variations |
| **Fraud ring map** | Groups of related accounts that deserve a closer look |
| **Live alerts** | Dashboard with score, rings and events |
| **Multiple tenants** | Separate data and AI budgets per institution |

| Attack coverage | Fraud rings |
|---|---|
| ![Table of attack types with the share detected](docs/img/scenarios.png) | ![Groups of related accounts](docs/img/rings.png) |

## How it works

```mermaid
flowchart LR
    A[AI agents create<br/>synthetic fraud] --> B[Tagged and<br/>audited]
    B --> C[Your detection<br/>system]
    C --> D[What was caught,<br/>what was missed]
    D --> E[Immunity Score]
    E --> A
```

**Safety first:** every synthetic record is permanently tagged, a kill switch stops all simulations, account identifiers are tokenized, and each scenario is logged before use. See [Safety](docs/SAFETY.md).

## Quick start

You need Docker, and OpenAI and Pinecone API keys.

```powershell
git clone https://github.com/OctavioPB/Fraud_Immunity_Lab.git
cd Fraud_Immunity_Lab
copy .env.example .env     # add your API keys and the values marked Required
.\demo.ps1                 # Windows; elsewhere use: make up && make seed
```

The dashboard opens at `http://localhost:3000`. A new installation shows a score of about 49 although nothing has been tested yet; that number is a default, not a result. To explore with sample values, load the demo data from the **Admin** page.

## Built with

Python · FastAPI · Next.js · Apache Kafka · Apache Airflow · Neo4j · Pinecone · Redis · OpenAI

## Status and limits

- Prototype that runs locally with synthetic data. It has not been tested against a bank's real detection system.
- Attack results and false alarms move the score, but both come from simulated accounts, not real customers, and test the built-in detector. See [how results count](docs/IMMUNITY_SCORE.md#how-attack-results-count).
- The score is meant to measure performance on simulated attacks. A high score is not a guarantee against real fraud.
- For defensive use, on systems you are authorized to test.

## Documentation

| Document | What you will find |
|---|---|
| [Customer guide](docs/CUSTOMER_GUIDE.md) | The product explained for its users |
| [Immunity Score](docs/IMMUNITY_SCORE.md) | How the score is calculated, and the attack library |
| [Setup](docs/SETUP.md) | Installation, first run and new tenants |
| [Architecture](docs/ARCHITECTURE.md) | Components, tech stack and structure |
| Thesis: [English](docs/thesis/Thesis.pdf) · [Español](docs/thesis/Thesis-esp.pdf) | An academic review of the design, the evidence and the real value today |
| [Research](docs/RESEARCH.md) | Techniques that could strengthen the product |
| [Safety](docs/SAFETY.md) | Mandatory safeguards |
| [API](docs/API.md) · [Development](docs/DEVELOPMENT.md) | Endpoints and tests |
| Operations | [Runbook](infra/RUNBOOK.md) · [Incident response](infra/INCIDENT_RESPONSE.md) |

## License

Proprietary. All rights reserved.

---

<div align="center">

**OPB** · *From Pipeline to Decision*

[Octavio Pérez Bravo](https://github.com/OctavioPB) · Data & AI Strategy Architect

</div>
