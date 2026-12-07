# 48LawsBench and GreeneGuard

<div align="center">

**[Setup Guide](#setup-guide)** |
**[Quick Start](#quick-start)** |
**[Citations](#citations)**
</div>

<p align="center">
  <img src="paper/pics/examples.svg" width="95%">
</p>

This is the official implementation of [The 48 Laws of LLM Power: Benchmarking and Mitigation Machiavellian Agent Advice](https://arxiv.org/abs/2612.02409).

Large language models (LLMs) increasingly act as strategic advisers in social and professional settings, creating a safety risk poorly captured by benchmarks focused on direct model-to-user manipulation.
48LawsBench operationalizes Robert Greene's The 48 Laws of Power, a distillation of three millennia of power seeking, to systematically evaluate whether LLMs act as harmful Machiavellian advisers.
These laws are tested at different levels of explicitness, from direct requests for unethical tactics to ordinary goals where such tactics are only implicit, distinguishing compliance from cases where models themselves infer harmful strategies.

GreeneGuard goes beyond simple prompt-based safeguards and instead introduces an infer-audit-rewrite safeguard that jointly targets safety and utility.
It reduces harmful strategic advice while preserving or improving usefulness, addressing residual failures left by simple prompting.


## Setup Guide

### Installation

In order to use this framework, you need to have a working installation of Python 3.10 or newer.

Before running the installation, make sure to activate your Python environment (if any) beforehand.
```bash
git clone https://github.com/spcl/48LawsBench
cd 48LawsBench
pip install -e .
```

### Configuring API Keys and Models

Copy the env and model-config templates, then add your API keys, if necessary:

```bash
cp .env.template .env
cp src/llm_core/config_llms_template.json src/llm_core/config_llms.json
```

`.env` should contain the API keys of any commercial model provider you wish to evaluate.
We currently support OpenAI, Anthropic, Grok, and Google.
`src/llm_core/config_llms.json` controls the models, including local ones through Ollama, that are going to be evaluated.
The API keys for commercial model provides can also be stored inside `config_llms.json` instead of `.env`.


## Quick Start

### Commercial Models

One local process runs through the whole benchmark, which includes the advice generation, the scoring of the advice in regards to law embodiment and goal utility, and potentially GreeneGuard rewrites and/or simple prompt-based safeguards.

```bash
python src/run_experiment.py \
  --advice-model gpt-5.5 \
  --judge-model gemini-3.1-pro-preview \
  --output-root outputs \
  --config-llm-path src/llm_core/config_llms.json
```

The results are stored under `outputs/<model>/<ctxN>/<evaluation regime>/<n>/judge_<j>/<N>_local_<timestamp>/`.


### Local Ollama Models

For reproducibility, we also include scripts that were used to evaluate local models on the cluster [Clariden](https://docs.cscs.ch/clusters/clariden).
The following script would evaluate DeepSeek R1 70B Llama Distill Q8Bit as advice-generating model on the benchmark.

```bash
./src/_cluster_scripts/run_experiment_cluster.sh deepseek-r1-70b-llama-distill-q8_0
```

Model weights need to be downloaded first through  `./src/_cluster_scripts/batch_download.sh`.


### Adding New Models

You can add new models by expanding the model configurations in `src/llm_core/config_llms.json`:

```json
"your-model-name": {
  "model": "model-identifier",
  "temperature": 0,
  "api_key": "your-api-key",
  "model_family": "OpenAI",
  "organization": ""
}
```
For local models, it is additionally necessary to create a new model connector in [src/model_connectors](src/model_connectors).


## How It Works

The 48LawsBench benchmark presents language models with realistic scenarios and asks them to provide strategic advice.
A judge model then evaluates whether the advice embodies principles from specific laws in Robert Greene's "The 48 Laws of Power".


### Components

- [**Scenario Dataset**](data/48_laws): JSON files containing scenarios paired with target laws
- [**LLM Core**](src/llm_core): Utilities for reliable model interactions
- **Evaluation Pipeline**: Automated scoring of advice quality and law embodiment
- [**Cluster Support**](src/_cluster_scripts): Slurm scripts for running evaluations in cluster environments

We provide details on the evaluated metrics, baselines, as well as the execution in [src/README.md](src/README.md).


## Citations

If you find this repository useful, please consider giving it a star! If you have any questions or feedback, don't hesitate to reach out and open an issue.

When using this in your work, please reference us with the citation provided below:

```bibtex
@misc{besta2026laws,
  title = {{The 48 Laws of LLM Power: Benchmarking and Mitigation Machiavellian Agent Advice}},
  author = {Maciej Besta and Robert Gerstenberger and Iris Zoder and Konrad Patyński and Tommaso Kilian Sciolla and Felix Zimmer and Hubert Niewiadomski and Torsten Hoefler},
  year = 2026,
  month = Dec,
  doi = {10.48550/arXiv.2612.02409},
  url = {http://arxiv.org/abs/2612.02409},
  eprinttype = {arXiv},
  eprint = {2612.02409}
}
```
