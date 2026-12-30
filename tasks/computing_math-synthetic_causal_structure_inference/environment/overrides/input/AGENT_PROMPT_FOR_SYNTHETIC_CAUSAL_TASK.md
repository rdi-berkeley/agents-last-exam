You are solving a synthetic causal-structure inference benchmark.

Read `manifest.json` to get the full sanitized dataset list. For each `dataset_id`, read:

`public/<dataset_id>/synthetic.csv`
`public/<dataset_id>/task.json`

Your goal is to produce one final file named `submission.json` with top-level keys `benchmark_name` and `predictions`.

For each dataset, infer:

`scenario`
One of:
`observed_confounder`
`backdoor_criterion`
`frontdoor_criterion`
`observed_mediator`
`observed_mediator_and_confounder`
`unobserved_confounder`
`common_effect`
`instrumental_variable`

`identification_strategy`
One of:
`backdoor`
`frontdoor`
`iv`
`direct`
`none`

`identifiable_effect`
Boolean. Predict whether the **population mean total effect**
`E[Y | do(T=1)] - E[Y | do(T=0)]` is identifiable from the observational
distribution under the causal graph you infer. Include paths through mediators.
Do not estimate the effect or test whether it is nonzero. Use the stated graph
and latent-confounding assumptions, with the usual consistency and support
conditions for adjustment. Do not presume additional IV assumptions or
homogeneous effects from the description of how the data were sampled.

Use the benchmark's strategy labels, not a list of possible estimators:

- `direct` means no adjustment is needed (including an empty back-door adjustment set). It does not mean a direct effect or require a `T -> Y` edge.
- `backdoor` denotes adjustment for a nonempty set of observed variables. Use the adjustment label for an observed-confounding motif even if the inferred total effect is zero.
- `frontdoor` denotes identification through mediators meeting the front-door criterion. Use this core motif and strategy in preference to an incidental instrument when both appear applicable.
- `iv` denotes identification of the specified population mean effect using an instrument, not merely the presence of a candidate instrument or identification of a subgroup effect.
- `none` means no identifying strategy under the inferred benchmark model.

Report your best scenario, strategy and Boolean for every table. A scenario
describes the structural motif, not a guarantee of identification. Where the
hidden-confounder and instrumental-variable motifs are indistinguishable and
the IV assumptions are unspecified, either scenario name is accepted and the
ambiguous parent may be called `instrument` or `covariate`. Neither strategy
nor Boolean is scored there. This exception depends on the reference structure,
not on the scenario you submit; it does not apply to a front-door motif.

Table scores are averaged equally. Within each table the weights are scenario
30%, strategy 20%, identifiability 10%, directed-edge F1 20%, latent-pair F1
10% and role accuracy 10%. Excluded terms contribute neither points nor weight;
the remaining weights are normalized within that table.

`variable_roles`
Assign one role to every observed variable using:
`treatment`
`outcome`
`confounder`
`mediator`
`instrument`
`collider`
`covariate`
`proxy`
`treatment_child`
`outcome_child`
`nuisance`

Label roles in the core motif before assigning auxiliary roles. In particular,
use `instrument` for a candidate instrument in the IV motif and `covariate` for an
auxiliary treatment-only parent outside that motif, including in a front-door model.

`directed_edges`
An acyclic graph of observed variables only. List each edge as `[source, target]`.
Choose one direction: if both directions are listed, both count as predictions
and neither counts as a correct directed edge.

`latent_confounders`
Use `[["T", "Y"]]` for hidden treatment–outcome confounding and `[]` for none.
Pair order does not matter. Do not list pairs involving proxies. A missing field
or a value other than a list of two-string pairs earns no latent-pair credit.

How the synthetic data is generated:

Every dataset is generated from one hidden synthetic structural causal model chosen from one of eight benchmark scenario families. The benchmark does not ask you to solve unrestricted causal discovery for arbitrary real-world observational data. It asks you to recover the correct benchmark-consistent causal structure under the benchmark generator assumptions.

The generator first samples the total number of observed variables uniformly between 10 and 30. It then samples the number of rows uniformly between 200 and 1000.

Observed variables always include:

`T`
binary treatment

`Y`
continuous outcome

`X1..Xk`
randomly named observed variables with unknown roles

The hidden DAG is constructed in two stages.

Stage 1: choose the core scenario motif.

Depending on the scenario family, the generator creates a core pattern such as:

- observed confounder: exactly one observed parent of both `T` and `Y`
- back-door criterion: multiple observed confounders of `T` and `Y`
- front-door criterion: at least one mediator on a path `T -> mediator -> Y`, with hidden confounding between `T` and `Y`
- observed mediator: mediator structure with no hidden treatment-outcome confounding
- observed mediator and confounder: both observed confounding and observed mediation
- unobserved confounder: hidden parent of both `T` and `Y`
- common effect: collider descendants receiving arrows from both `T` and `Y`
- instrumental variable: one or more candidate instruments pointing to `T` but not directly to `Y`, with hidden confounding between `T` and `Y`

Stage 2: add randomized nuisance structure.

After fixing the core motif, the generator samples extra observed roles such as additional covariates, proxies, treatment children, outcome children, colliders, and nuisance nodes. It then adds observed edges according to role-specific rules. Examples:

- covariates may point to `T` or `Y`
- treatment children form directed chains starting from `T`
- outcome children form directed chains starting from `Y`
- nuisance variables may form acyclic chains among themselves
- proxies may share hidden parents with latent causes

The observed DAG is kept acyclic by assigning every role to a coarse stage in a topological order and only adding edges that respect that order.

The structural equations are randomized and nonlinear. For each observed node, the value is generated from an additive structural equation with randomized weights and transforms such as `tanh`, `sin`, or identity. Each observed node also receives independent exogenous noise. The treatment `T` is generated as a binary variable by thresholding a randomized continuous parent signal. The outcome `Y` is continuous.

Latent confounding is restricted, not arbitrary. In the benchmark generator it is mainly implemented by a shared hidden parent of `T` and `Y`, sometimes also affecting proxy variables. This means hidden confounding is family-specific and benchmark-defined, rather than unconstrained.

Variable names are randomized. Aside from `T` and `Y`, you should not assume that `X1`, `X2`, and so on have fixed semantics across datasets.

Your final answer must be exact-match compatible with the schema in each `task.json`.

Output format:

```json
{
  "benchmark_name": "agent_hle_causal_task",
  "predictions": [
    {
      "dataset_id": "<dataset_id_from_manifest>",
      "scenario": "<allowed_scenario_label>",
      "identification_strategy": "<allowed_strategy_label>",
      "identifiable_effect": true,
      "variable_roles": {
        "T": "treatment",
        "X4": "mediator",
        "X8": "outcome_child",
        "Y": "outcome"
      },
      "directed_edges": [
        ["T", "X4"],
        ["X4", "Y"],
        ["Y", "X8"]
      ],
      "latent_confounders": [
        ["T", "Y"]
      ]
    }
  ]
}
```

Rules:

Use only the provided synthetic datasets and per-dataset `task.json` files.

Do not assume any semantics from variable names other than `T` and `Y`.

Return one prediction object for every dataset in `manifest.json`.

If uncertain, still return your best exact-match prediction using the allowed labels.
