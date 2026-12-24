# rf-theia

A **Robot Framework + TPT** testing harness for **Theia / Artheia**: a reusable,
pip-installable library that drives the live supervisor, reads the `Tracer.hh`
feed, and asserts end-to-end signal flow across Functional Clusters.

This repo is the **harness only** — the reusable library. The `.robot` *scenarios*
that test a specific Theia live in the consuming project (e.g. `theia` at
`testing/scenarios/`) and import this library as `rf_theia.TheiaTestLibrary`.

## Install

Into the consuming workspace's venv:

```sh
pip install -e /path/to/rf-theia[mcp,dev]
# or, from a deb install:  pip install --find-links /opt/theia/wheels rf-theia
```

## Writing a scenario

The harness exposes one Robot library, `rf_theia.TheiaTestLibrary` — a single
entry point with role-named keywords plus direct TPT idioms. A scenario from
theia's `testing/scenarios/platform/executor/restart_strategies.robot` (its
documentation lines left out):

```robotframework
*** Settings ***
Library          rf_theia.TheiaTestLibrary

Suite Setup       Run Keywords
...                   Load Rig             %{RIG_JSON=${CURDIR}/../../fixtures/demo_rig.json}
...                   AND   Load Supervision    %{EXECUTOR_YAML=${CURDIR}/../../fixtures/central_host_executor.yaml}
Suite Teardown    Tear Down Rig

*** Test Cases ***
Rest For One Cascade On Core Sup
    [Tags]    platform-executor    supervision    live    rest-for-one    priority-high

    Crash Child    crypto

    Assert Restart Order    within=15s
    Assert Healthy          crypto         within=10s
    Assert Healthy          sm             within=15s
    Assert Healthy          network_sup    within=15s

    Assert Restart Within Limit    crypto
    Assert Restart Within Limit    sm
    Assert Restart Within Limit    network_sup

    Verdict    pass
```

Keywords cover: rig load/teardown, the supervision tree (`Crash Child`,
`Assert Restart Order`, `Assert Healthy`), flows and `gen_statem` FCs
(`Start State Machine`, `Emit Event`, `Wait For State`, the `… Statem …`
keywords), trace assertions (`Open Trace`, `Assert Eventually` / `Always` /
`Never`), components and topology checks. The keyword reference is the wiki's
[Writing Scenarios](https://github.com/perotheia/rf-theia/wiki/Writing-Scenarios)
page.

## MCP server (Claude Code)

`run_mcp.sh` launches an MCP server exposing the harness — `run_scenario`,
`list_scenarios`, `list_keywords`, `analyze_trace`, … It resolves the consuming
repo's scenario tree from the environment:

| Var | Meaning | Default |
| --- | --- | --- |
| `RF_THEIA_WORKSPACE` | the consuming workspace root (holds the `.venv`) | the dir holding `rf-theia/` |
| `RF_THEIA_SCENARIOS` | the `.robot` scenario tree | `$RF_THEIA_WORKSPACE/testing/scenarios` |

Point the workspace's `.mcp.json` at `rf-theia/run_mcp.sh`.

## Layout

```
rf_theia/
  TheiaTestLibrary.py   the single Robot library entry point
  adapters/             supervisor client, trace feed + trace decoder, statem
                        (hybrid automata), Mender install simulation, the MCP server
  runtime/  testkit/  tpt_engine/  assessment/
pyproject.toml          the rf-theia package (console scripts: rf-theia-mcp)
run_mcp.sh              MCP launcher (resolves the consuming repo's scenarios)
```

Consumed as a git submodule mounted at `rf-theia/` in the umbrella repo.

## License

Apache-2.0 — see [LICENSE](LICENSE).
