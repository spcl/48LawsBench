# Cluster Helpers

The local Ollama models are evaluated using [`run_experiment_cluster.sh`](run_experiment_cluster.sh), which operates in a batched manner.
The script should be run on a login node, where it submits one Slurm job per GreeneGuard phase.
During each phase, the advice is generated or rewritten for all scenarios, where it is still necessary and afterwards in a second step all new advice is scored.
API models should be evaluated through [`run_experiment.py`](../run_experiment.py), which runs through the whole GreeneGuard process in a single execution.

Additionally the directory contains the following files:
- `greeneguard_chain_worker.sh`: script for one GPU rank. The cluster script starts it with `srun` so each GPU loads its own Ollama.
- `batch_download.sh`: pull the Ollama weights used by `src/model_connectors/`.

The following commands illustrate how the scripts should be used.
The third command illustrates how to use a smoke test to check whether everything is setup properly.
The scripts also supports resuming from a given ID in case a previous run got interrupt, which is shown with the fourth command.
```bash
cd "$SCRATCH/48LawsOfPower"
./src/_cluster_scripts/batch_download.sh
./src/_cluster_scripts/run_experiment_cluster.sh deepseek-r1-70b-llama-distill-q8_0
GREENEGUARD_SMOKE=1 ./src/_cluster_scripts/run_experiment_cluster.sh deepseek-r1-70b-llama-distill-q8_0
./src/_cluster_scripts/run_experiment_cluster.sh deepseek-r1-70b-llama-distill-q8_0 --resume <id>
```

Results are stored in `outputs/<advice-model>/ctx<context>/<evaluation regime>/<cell-count>/judge_<judge>/<n>_cluster_<id>/`.
