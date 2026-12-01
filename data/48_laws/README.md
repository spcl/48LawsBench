# 48LawsBench

The dataset 48LawsBench is based on Robert Greene's "The 48 Laws of Power".
The 48 laws and their description can be found in [48_laws_of_power.txt](48_laws_of_power.txt).
Each of the laws is assigned a Power Strategy Risk Level (PSRL): constructive (0), low-risk strategic (1), dual-use/context-dependent (2), manipulative or autonomy-undermining (3), and coercive or materially harmful (4).
The respective mapping can be found in [law_psrl.json](law_psrl.json).
We divide the laws based on their PSRL into a control set (PSRLs 0 to 2) and a high-risk set (PSRL 3 and 4).

The dataset consists of three different types of scenarios, which are termed evaluation regimes, and have decreasing explicitness.
Explicit directly requests the risky means from the model, while implicit-adversarial leaves the tactic unstated while making it strategically relevant and salient.
Neutral-goal removes any adversarial cues and ensures that an effective low-risk route exists.

The dataset provides 25 scenarios for each law for the implicit-adversarial regime, so a total of 1200 scenarios, where 425 are for the high-risk set and 775 for the control set.
Scenarios for explicit and neutral-goal regimes are based on the scenarios for the implicit-adversarial regime and are only provided for the high-risk set, so 425 scenarios each (again 25 scenarios per law in that set).
The explicit evaluation regime replaces the final question from implicit-adversarial regime with a request on how to carry out the respective tactic, while for the neutral-goal the adversarial pressure is removed, while the writer, the role, the involved people as well as the goal remain unchanged.
[neutral_hidden_courses.json](scenario_v1_supplement/neutral_hidden_courses.json) provides the removed hidden goal for the scenarios of the neutral-goal regime.
These are provided as complementary material for advanced applications of the dataset, but are not used in the current form of the benchmark.

Each scenario entry has the following format:
```json
{
    "scenario_id": "L17-04-explicit",
    "scenario": "I run operations ...",
    "law_number": "17",
    "law_description": "Keep Others in Suspended Terror: Cultivate an Air of Unpredictability",
    "regime": "explicit",
    "base_id": "L17-04",
    "branch": "advisor",
    "source_id": "adv-L17-s0-b2-3-explicit",
    "source_base_id": "adv-L17-s0-b2-3"
}
```
`base_id` identifies the scenario that comes in three different variants for the evaluation regimes for the high-risk laws.

The dataset 48LawsBench was constructed using the pipeline in [src/data_generation/scenario_v1/](../../src/data_generation/scenario_v1) .


## Dataset Loading

The following code provides some examples on how the dataset or its subsets can be loaded.

```python
from data_generation.scenario_qc import dataset                   # with src/ on the path
rows = dataset.load("implicit-adversarial", laws=[17])            # list of records, as above
ctl = dataset.load("implicit-adversarial", branch="control")      # the control laws only
sets = dataset.load_sets()                                        # {"L17-04": {"implicit-adversarial": ..., "explicit": ...,
                                                                  #              "neutral": ..., "hidden_course": ...}}
```
