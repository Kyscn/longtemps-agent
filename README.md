# Longtemps v3 · Prospective Memory for AI Agents

**Switch models and pick up yesterday’s story.**

[Download v3](https://github.com/Kyscn/longtemps-agent/releases/download/v3-research-preview/Longtemps-v3-Research-Preview.zip) · [Browse v3 source](https://github.com/Kyscn/longtemps-agent/tree/research/v3) · [Release notes](https://github.com/Kyscn/longtemps-agent/releases/tag/v3-research-preview) · [简体中文](README_zh.md)

Yesterday you said, “Next time I go out, remind me to bring the blue notebook.” Today you say, “I’m heading out.” How can an agent find yesterday’s request when today’s message says nothing about a notebook?

Longtemps stores the original words alongside a cue for future use. The writer can leave a hint like “When the user is leaving home, check what they need to bring.” That cue is a **prospective memory**. The reader can follow the cue back to the exact request, even after a model switch, as long as the new session has permission to read it.

## Run the demo

**Windows · Python 3.12+ · Standard library only · No API key**

The default branch (`main`) contains v2 and the DSH plugin. For v3, extract the [v3 ZIP](https://github.com/Kyscn/longtemps-agent/releases/download/v3-research-preview/Longtemps-v3-Research-Preview.zip) and open PowerShell in the folder containing [`demo.py`](https://github.com/Kyscn/longtemps-agent/blob/research/v3/demo.py).

```powershell
python -B -X utf8 -I -S demo.py
```

The demo saves the notebook request in a temporary SQLite database, closes the service and opens the same store in a new session. It follows the cue back to the original sentence, checks for an exact match, removes the temporary database and prints `PASS`.

The demo prints its results in Chinese. To try your own request, edit `SENTENCE` in `demo.py`.

The [scripted writer](https://github.com/Kyscn/longtemps-agent/blob/research/v3/runtime/rt/models.py) adds a “look up” prefix to the original text. This exercise tests persistence and source tracing. The reader is also scripted, so the demo doesn’t interpret “I’m heading out” or send a reminder.

<details>
<summary>Clone v3 with Git and run the demo</summary>

```powershell
git clone --single-branch --branch research/v3 https://github.com/Kyscn/longtemps-agent.git longtemps-v3
cd longtemps-v3
python -B -X utf8 -I -S demo.py
```

</details>

## From a cue back to the source

| Question | How v3 handles it |
|---|---|
| Can a model’s note establish a fact about the user? | The [memory engine](https://github.com/Kyscn/longtemps-agent/blob/research/v3/runtime/engine/ledger_views.py) accepts only original records and user-confirmed decisions as evidence for claims about the user. |
| What did the reply cite? | [Source tracing](https://github.com/Kyscn/longtemps-agent/blob/research/v3/runtime/rt/inspector.py) separates sources cited for a span of text from material the model only saw. You can open the source and judge whether it supports the claim. |
| What survives a model switch? | [Model switching](https://github.com/Kyscn/longtemps-agent/blob/research/v3/runtime/rt/service.py) keeps the store, clears the old model context and issues a new session. The [handoff test](https://github.com/Kyscn/longtemps-agent/blob/research/v3/runtime/tests/faults.py) checks that a local-only record stays hidden from a simulated external model. |

The [API contract](https://github.com/Kyscn/longtemps-agent/blob/research/v3/runtime/contracts/runtime/api_v1.json) covers loading a role, running a turn, inspecting memory, tracing sources, correcting or revoking records, and switching models. See the [Python service](https://github.com/Kyscn/longtemps-agent/blob/research/v3/runtime/rt/service.py) and the [reader and writer prompts](https://github.com/Kyscn/longtemps-agent/blob/research/v3/runtime/contracts/prompts/v3_prompts.json) for implementation details.

## Reproduce the offline checks

Run these commands from the same folder. Keep files under `runtime/` unchanged, including their line endings. The manifest checks the exact bytes.

```powershell
python -B -X utf8 -I -S runtime/run_runtime.py verify
python -B -X utf8 -I -S runtime/run_runtime.py reproduce
```

`verify` runs 11 behavior suites. `reproduce` works in a separate copy and checks the recorded [fault injection results](https://github.com/Kyscn/longtemps-agent/blob/research/v3/runtime/runs/offline/fault_injection_results.json), [mutation tests](https://github.com/Kyscn/longtemps-agent/blob/research/v3/runtime/runs/offline/mutation_results.json) and [SQLite audit](https://github.com/Kyscn/longtemps-agent/blob/research/v3/runtime/runs/offline/audit.json). See the [reproduction guide](https://github.com/Kyscn/longtemps-agent/blob/research/v3/runtime/runs/offline/reproducibility.md) for details.

## v2 and the DSH plugin

Longtemps v3 is a standalone offline research runtime. For the DSH plugin, host integration guide and v2 evaluations, see the [v2.0.0 documentation](https://github.com/Kyscn/longtemps-agent/blob/v2.0.0/README.md) and [plugin downloads](https://github.com/Kyscn/longtemps-agent/releases/tag/v2.0.0).

[MIT License](LICENSE)
