# LARS | [FAST '27 Fall Artifact Evaluation](https://fast27fallae.usenix.hotcrp.com/)

This artifact contains the core LARS source code, evaluation tools and two examples from 18,290 production incidents.

| Path | Contents and role |
| --- | --- |
| [Deployment/](Deployment/) | [Offline Setup](Deployment/Offline_Setup/) builds the vector indexes, component rules and code graph. [Online Diagnosis](Deployment/Online_Diagnosis/) locates faults, assesses root causes and proposes repairs (Figures 7–8). |
| [Experimental_Evaluation/](Experimental_Evaluation/) | [Five baselines](Experimental_Evaluation/Baseline_Methods/), [evaluation metrics](Experimental_Evaluation/Evaluation_Metrics/) and [ablation experiments](Experimental_Evaluation/Ablation_Experiments/) for §6. |
| [Failure_incident_Examples/](https://github.com/hust-DFS/LARS_Artifacts/releases/tag/v1.0.0) | Symptoms and logs for diagnosis, plus reference causes and actions for scoring. |
| [outputs/LARS/](outputs/LARS/) | Both case reports, model predictions, localization metrics and a scored comparison with the references. |
| [requirements.txt](requirements.txt) | Python dependencies for the two examples. |
| [README.md](README.md) | Setup, commands and expected results. |

## Getting Started Instructions

### 1. Configure the environment

Run from the repository root in Bash on Linux or macOS. Allow 30 minutes for installation and the offline check on 4.72 GB of evidence.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

If `Failure_incident_Examples/` is missing, run these commands from the repository root to download and extract both cases from GitHub Releases.

```bash
curl -fL --retry 3 -o Failure_incident_Examples.zip \
  https://github.com/hust-DFS/LARS_Artifacts/releases/download/v1.0.0/Failure_incident_Examples.zip &&
  python -m zipfile -e Failure_incident_Examples.zip .
```

## Detailed Instructions

### 2. Run the two examples

**Offline verification** extracts log observations and recomputes component localization from the [saved predictions](outputs/LARS/predictions.jsonl). No API key, GPU or database is required.

```bash
python -B -X utf8 -m Deployment.Online_Diagnosis.lars paper --mode check
python -B -X utf8 -m Experimental_Evaluation.Evaluation_Metrics.lars.paper_metrics --run-dir outputs/LARS
```

For an **optional online run**, use your own OpenAI-compatible HTTPS endpoint, API key and JSON-capable chat model. Diagnosis sends symptoms and selected evidence. Scoring sends the predictions, cited evidence and reference answers in separate requests to the same model. Both steps may incur charges.

```bash
read -rp "API base URL: " LARS_BASE_URL
read -rsp "API key: " LARS_API_KEY
echo
read -rp "Chat model ID: " LARS_MODEL
export LARS_BASE_URL LARS_API_KEY LARS_MODEL
RUN="runs/$(date +%Y%m%d-%H%M%S)"
python -B -X utf8 -m Deployment.Online_Diagnosis.lars paper --mode run --output-dir "$RUN"
python -B -X utf8 -m Experimental_Evaluation.Evaluation_Metrics.lars.paper_metrics --run-dir "$RUN"
python -B -X utf8 -m Experimental_Evaluation.Evaluation_Metrics.lars.paper_metrics --run-dir "$RUN" --judge-same-model
```

For a local comparison without model scoring, replace `--judge-same-model` with `--compare` in the last command.

### 3. Verify the example results

The offline check reports **56 observations per case**, 9 layers, 35 components and 7 LFHI components.

| Saved report | Predicted component | Root cause predicted by LARS | Remediation proposed by LARS | LLMR | LLMA |
| --- | --- | --- | --- | ---: | ---: |
| [Case 1](outputs/LARS/case-1.md) | C20 | C20 may fail to decode type 88 messages from C9, causing `do_recovery` to requeue requests. | Match C9 and C20 logs by `chain_id`. If C9 sends incomplete messages, fix routing and validate payload lengths. If intact messages fail after reconnection, fix C20 receive buffering. | 52.50% | 46.50% |
| [Case 2](outputs/LARS/case-2.md) | C20 | Longer recovery sleep intervals and a lower recovery rate may slow backfill during the C20 upgrade. | If backfill stops and the upgrade changed the sleep settings, restore their previous values and verify that the backfill count decreases. | 52.50% | 47.50% |

- [Offline localization](outputs/LARS/paper_metrics.json) gives **Ploc = Rloc = F1loc = 0.50** across both cases.
- [Model scores](outputs/LARS/paper_metrics_llm.json) average **LLMR = 52.50%** and **LLMA = 47.00%** across both cases.


