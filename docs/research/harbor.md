# Running gcode with Harbor

Research for [#34](https://github.com/jimpablo/gcode/issues/34). Read on 2026-12-26: Harbor 0.31.0 and Terminal-Bench 2.1 (89 tasks).
No task was run, so everything about real runs is a forecast.

## The answer

- **It can be done with one small Python file**, under 90 lines. It copies a gcode wheel into the task's container and lets `uv` fetch Python 3.14.
- **On a Mac with an Apple chip, most tasks have to be emulated.** 85 of the 89 task images exist only for Intel/AMD (amd64). Others have run them this way, but it can be slow, and the two QEMU tasks are likely to fail.
- **Cloud sandboxes cost little:** about $0.01 to $0.10 for one round of the small set below.
- **Small set:** 9 tasks, 3 runs each. About $0.35 of DeepSeek tokens and 2 hours, one run at a time.
- **All 89 tasks, one run each:** $1.60 to $3.70 of tokens and 11 to 17 hours, one at a time.
- **Harbor saves pass or fail, time and logs by itself.** Tokens and steps have to come from gcode, which does not save them yet.
- **Scores will not match the harness leaderboard exactly.** DeepSeek's own API now serves a newer model than the leaderboard used.

Labels: **Confirmed** = read in a source or checked by me. **My conclusion** = follows from sources, not tried. **Unknown** = nobody knows until we try.

Harbor words: a *trial* is one run of one task. A *job* is a group of trials.

## 1. What the adapter needs

**Confirmed**

- Extend `BaseInstalledAgent` and write `name()`, `install()` and `run()`. Harbor loads the class with `-a module:Class` ([docs][custom-agents]).
- `install()` gets 360 seconds by default, apart from the task's own time limit ([source][setup-timeout]).
- Being off PyPI is no problem. `uv build --wheel` makes a 27 KB wheel, and Harbor has `upload_file` to copy it in. The packages gcode depends on still come from PyPI.
- Python 3.14 is no problem on paper. `uv` offers a ready build for Linux on both chip types, and all 16 packages have ready wheels for both (checked with `uv pip compile`).
- The plain `ubuntu:24.04` task images have no `curl`, no Python and no certificates. gcode's HTTP library uses the system's certificates on Linux, so the adapter must install `ca-certificates` ([Harbor helper][sysdeps]).
- If gcode exits with an error, the task is still graded and the run is not retried. A rate limit error is retried only if you pass `-r` ([docs][errors]). Harbor's built-in patterns do not cover "server overloaded" (5xx) errors, so the sketch adds one ([source][patterns]).

**My conclusion: two traps**

- *Prompt on the command line.* gcode takes the task text as an argument. If the model runs `pkill -f server.py` and the task text contains `server.py`, it kills gcode too. Harbor's Pi adapter [avoids this on purpose][pi-pkill]. gcode should learn to read the prompt from stdin.
- *Time limit.* Harbor still collects the logs after a time limit, so gcode's saved record must be written step by step, not at the end.

### Sketch of the adapter (UNTESTED)

It loads in Harbor 0.31.0 and produces the expected commands against a fake environment that only prints them. It has never run in a container or with a model.

```python
import json
import shlex
from pathlib import Path

from harbor.agents.agent_auth_resolution import ModelConnectionSpec
from harbor.agents.capabilities import AgentCapabilities
from harbor.agents.installed.base import (
    ApiRateLimitError,
    BaseInstalledAgent,
    ErrorPattern,
    with_prompt_template,
)
from harbor.models.model_api_format import ModelApiFormat

ROOT = "/installed-agent"  # keep everything of ours out of the task's way
UV_ENV = {
    "UV_INSTALL_DIR": f"{ROOT}/uv",
    "UV_NO_MODIFY_PATH": "1",
    "UV_PYTHON_INSTALL_DIR": f"{ROOT}/python",
    "UV_TOOL_DIR": f"{ROOT}/tools",
    "UV_TOOL_BIN_DIR": f"{ROOT}/bin",
}


class Gcode(BaseInstalledAgent):
    capabilities = AgentCapabilities(base_url=True)
    MODEL_CONNECTION = ModelConnectionSpec(
        supported_api_formats=[ModelApiFormat.ANTHROPIC_MESSAGES],
        default_api_format_by_provider={"default": ModelApiFormat.ANTHROPIC_MESSAGES},
        base_url_destination_names={"default": None},  # goes into models.json
    )
    # A busy model server is not gcode's fault: let Harbor retry the run.
    ERROR_PATTERNS = [
        *BaseInstalledAgent.ERROR_PATTERNS,
        ErrorPattern(r"error code: 5\d\d|overloaded", ApiRateLimitError),
    ]

    def __init__(self, *args, wheel: str, max_tokens: int = 384_000, **kwargs):
        super().__init__(*args, **kwargs)
        self.wheel = Path(wheel)
        self.max_tokens = int(max_tokens)

    @staticmethod
    def name() -> str:
        return "gcode"

    async def install(self, environment) -> None:
        await self.ensure_system_dependencies(environment, ("curl", "ca_certificates"))
        await self.exec_as_agent(environment, f"mkdir -p {ROOT}")
        wheel = f"{ROOT}/{self.wheel.name}"
        await environment.upload_file(self.wheel, wheel)
        await self.exec_as_agent(
            environment,
            "curl -LsSf https://astral.sh/uv/install.sh | sh && "
            f"{ROOT}/uv/uv tool install --python 3.14 {wheel}",
            env=UV_ENV,
        )

    @with_prompt_template
    async def run(self, instruction, environment, context) -> None:
        model = self.model_connection
        models_json = {
            "providers": {
                model.provider: {
                    "baseUrl": model.execution_base_url,
                    "api": "anthropic-messages",
                    "apiKey": "$GCODE_API_KEY",  # the name, not the key
                    "models": [{"id": model.model_id, "maxTokens": self.max_tokens}],
                }
            }
        }
        await self._upload_config_text(
            environment,
            content=json.dumps(models_json),
            remote_path=f"{ROOT}/models.json",
            filename="models.json",
        )
        await self.exec_as_agent(
            environment,
            f"{ROOT}/bin/gcode --model {shlex.quote(self.model_name)} "
            f"-- {shlex.quote(instruction)} "
            f"</dev/null 2>&1 | tee {self.environment_logs_dir}/gcode.txt",
            env={"GCODE_HOME": ROOT, "GCODE_API_KEY": model.api_key or ""},
        )

    def populate_context_post_run(self, context) -> None:
        """Later: read gcode's own record from self.logs_dir and fill in tokens."""
```

## 2. Where the tasks can run

**Confirmed**

- I asked Docker Hub about all 89 task images. 85 are amd64 only. Four also have an arm64 version: `hf-model-inference`, `mteb-leaderboard`, `mteb-retrieve` and `pytorch-model-recovery` ([example][hub-example]). All images together are about 21 GB to download.
- Harbor uses these ready images unless you pass `--force-build` ([source][prebuilt]).
- Somebody ran them on an M4 Pro through Rosetta, Apple's translator for Intel programs. `qemu-alpine-ssh` failed there ([issue 195][tb-195]). Another person ran 30 tasks with Pi on an M4 Pro ([issue 271][tb-271]).
- Docker Desktop has a Rosetta switch, which is off by default ([docs][docker-settings]). Without it Docker uses QEMU, which "can be much slower" for heavy computing ([docs][docker-multi]).
- Most tasks ask for 1 CPU and 2 GB of memory. Some ask for 4 or 8 GB.
- `--force-build` can build for arm64, but at least three tasks can no longer be built because their downloads are gone: `fix-git` ([261][tb-261]), `make-doom-for-mips` and `make-mips-interpreter` ([246][tb-246]).

**My conclusion**

- Turn Rosetta on, give Docker at least 4 GB of memory for the small set (more than 8 GB for all tasks), set `DOCKER_DEFAULT_PLATFORM=linux/amd64`, and run one or two trials at a time.
- Do not use `--force-build` for scores. It changes the machine under test.

**Only a try can show:** whether the images start on a given Mac, how much slower they are, whether slow tasks then hit their time limit, and whether Python 3.14 works under Rosetta. Harbor's `oracle` agent runs the official solution, so it tests all of this except gcode itself, without a model key.

**Other places** (prices read 2026-12-26; they change)

| Place | Price | 1 CPU + 2 GB, per hour | Free part |
|---|---|---|---|
| [Hugging Face sandbox][hf-price] | $0.01/h for 2 CPU + 16 GB | $0.01 | none; needs credit first |
| [Daytona][daytona-price] | $0.0504 per CPU-h, $0.0162 per GiB-h | $0.08 | $200 |
| [E2B][e2b-price] | same as Daytona | $0.08 | $100, once |
| [Modal][modal-price] | $0.1419 per core-h (1 core = 2 CPU), $0.024 per GiB-h | $0.12 | $30 a month |
| [DigitalOcean][do-price] | $0.143/h for 8 CPU + 16 GB | whole machine | none |

A full round of 89 tasks would cost about $2 on Daytona or E2B (my estimate: each task's own size, plus 3 minutes of overhead per trial). Harbor has built-in support for the first four, for example `-e daytona` or `-e hf-sandbox`. On DigitalOcean you rent a normal Linux machine and use Docker there.

## 3. A fixed set, several runs each

**Confirmed** ([run a job][run-job], [config files][job-configs]): `-i` picks a task and can be repeated, `-k` sets runs per task (default 1), `-n` sets trials at the same time (default 4), `-r` sets retries (default 0). All of it can live in a YAML file, so the set can be kept in the repo. Harbor 0.31.0 accepts this command (I only printed the settings):

```sh
uv build --wheel
export DEEPSEEK_API_KEY=... HARBOR_TELEMETRY=off
PYTHONPATH=. harbor run -d terminal-bench/terminal-bench-2-1 \
  -a gcode_harbor:Gcode --ak wheel=dist/gcode-0.1.0-py3-none-any.whl \
  -m deepseek/deepseek-flash --base-url https://api.deepseek.com/anthropic \
  -i '*/headless-terminal' -i '*/pypi-server' -k 3 -n 1 -r 2
```

### Suggested set

The numbers come from two public data sets with DeepSeek V4.1 Flash at high effort: [mini-harness][mini-trials] (10 harnesses × 3 runs) and the [harness leaderboard][board-data] (29 harnesses × 3 runs).

Rule, in this order:

1. Passed in 6 to 27 of the 30 mini-harness runs. 37 tasks left.
2. Half of the runs took at most 5 minutes and cost at most $0.03. 11 left.
3. At most 2 of 30 runs hit the time limit. 10 left.
4. On the leaderboard, passed in 10% to 95% of runs and within 30 points of mini-harness. 7 left.
5. Drop `sanitize-git-repo`: its checker can fail a correct answer ([239][tb-239]). 6 left.
6. Add three server tasks. They break step 1 on purpose: most harnesses pass, but 4 to 7 of the 29 *never* do. They show whether a server keeps running after gcode exits.

| Task | mini-harness | Leaderboard | Minutes | Tokens |
|---|---|---|---|---|
| `build-pov-ray` | 27/30 | 90% | 3.4 | $0.017 |
| `cancel-async-tasks` | 22/30 | 72% | 2.2 | $0.011 |
| `chess-best-move` | 23/30 | 80% | 4.4 | $0.022 |
| `configure-git-webserver` | 16/30 | 51% | 2.4 | $0.012 |
| `headless-terminal` | 25/30 | 85% | 3.3 | $0.017 |
| `model-extraction-relu-logits` | 18/30 | 44% | 5.5 | $0.026 |
| `hf-model-inference` (server) | 29/30 | 79% | 2.0 | $0.004 |
| `kv-store-grpc` (server) | 30/30 | 71% | 1.0 | $0.003 |
| `pypi-server` (server) | 30/30 | 75% | 1.1 | $0.004 |
| **One round** | | | **25** | **$0.11** |

Minutes and tokens are averages per run. Add 1 to 3 minutes per run for starting, installing and checking. Prices are DeepSeek's off-peak prices; peak hours cost double.

- **Three rounds:** about $0.35 and 2 hours, one at a time on a normal Linux machine. **Unknown** on an emulating Mac.
- **What to expect:** the ten harnesses passed 17 to 26 of 27. Pi passed 23, mini-swe-agent 25.
- **What it can show:** big differences only. One or two passes more or less is chance.
- **Known flaws:** the text of `cancel-async-tasks` leaves out something that is checked ([238][tb-238]), `configure-git-webserver` can pass without working SSH ([133][tb-133]), and the answer to `model-extraction-relu-logits` can be read from a file ([228][tb-228]).
- **First smoke test:** `log-summary-date-ranges`. It took about 20 seconds.

**A full round of 89 tasks** in mini-harness cost $1.56 to $3.72 per harness (Pi: $1.74) and took 11 to 17 hours of agent time (Pi: 11).

## 4. Model address, key and `models.json`

**Confirmed**

- `-m provider/model` and `--base-url` reach the adapter as `self.model_connection` ([docs][custom-agents]). Harbor already knows that `deepseek` uses `DEEPSEEK_API_KEY`, but it only knows DeepSeek's OpenAI address. gcode speaks the Anthropic format, so `--base-url` is needed ([source][deepseek-provider], [DeepSeek docs][ds-anthropic]).
- For another provider, `--api-key-name NAME` names the variable that holds the key.
- Your own `~/.gcode/models.json` does not need to go in. The adapter writes a new one with one model and `"apiKey": "$GCODE_API_KEY"`, and points `GCODE_HOME` at it. The real key travels only as an environment variable.
- Harbor hides keys in the settings it saves and cleans them out of the job folder ([source][templatize], [source][scrub]).

**My conclusion:** the model can still read the key, because its shell commands inherit gcode's environment. Use a separate key with a low spending limit.

## 5. What Harbor saves

Each trial gets a folder `jobs/<job>/<trial>/` ([layout][paths], [result fields][result]).

| What | Who provides it |
|---|---|
| Pass or fail, checker output | Harbor |
| Time for setup, install, agent and check | Harbor |
| Error type, such as a time limit | Harbor |
| Files gcode writes to `/logs/agent` | Harbor copies them, also after a time limit |
| Tokens and cost | The adapter, in `populate_context_post_run()` ([fields][context]) |
| Steps | The adapter, as `trajectory.json` in Harbor's ATIF format ([docs][custom-agents]) |

**My conclusion**

- Today gcode prints only the last answer, so tokens and steps stay empty. It needs a saved record of each run first.
- Harbor counts cached tokens as part of the input. So `n_input_tokens` is gcode's `input + cache_read + cache_write`, and `n_cache_tokens` is `cache_read`.
- Harbor does not work out the cost. The adapter has to multiply tokens by price.
- Start with tokens only. ATIF can wait, but look at its new version 2 first: it becomes the default on 2027-04-01.

## 6. Comparing with the harness leaderboard

**Confirmed** ([leaderboard][board], [task settings][board-benchmarks], [model settings][board-models])

| Setting | Leaderboard |
|---|---|
| Tasks | 87 of the 89, without `qemu-startup` and `qemu-alpine-ssh` |
| Runs | 3 per task, with the task's own time limit |
| Harbor | 0.24.0, on Hugging Face sandboxes |
| Models | DeepSeek-V4.1-Flash and GLM-5.3-Flash at low and high effort, and others |
| DeepSeek version | the [first open weights][ds-weights], from September 2026 |
| Longest reply | 393,216 tokens |
| Temperature | not sent by most harnesses, Claude Code and Pi included |
| Effort | forced on every call |
| Seeing the answer | counts as a fail |

Results for DeepSeek at high effort: best 82.8%, Claude Code 77.4%, Pi 73.2%, mini-swe-agent 72.4%, worst 57.1%. Each has an error margin of 9 to 10 points ([data][board-data]).

There are three different DeepSeek V4.1 Flash models in play:

| Version | Who uses it |
|---|---|
| September release | the leaderboard |
| 1017 (October) | mini-harness |
| 1214 (December) | DeepSeek's own API today, as `deepseek-flash` ([news][ds-news]) |

- gcode sends no effort setting. DeepSeek's API then uses `high` ([docs][ds-thinking]), so that part already fits.
- DeepInfra still serves the September version and has an [Anthropic address][deepinfra] that gcode could use. **Unknown:** which effort it uses when none is sent. gcode would need an effort setting to be sure.

**My conclusion:** the fair test is to run gcode and Pi on the same tasks, model, machine and day. Harbor already has a Pi adapter. Use leaderboard numbers only as a rough guide.

## Still unknown

- Whether the images run well enough on an Apple chip, and how much slower they are.
- Whether the sketch works in a real container, and how long the install takes.
- Whether gcode's process is really stopped when a time limit is hit.
- Whether servers started by gcode keep running after it exits. The code suggests so.
- How far the 1214 model moves the pass rates above.

## Suggested order

1. Run the `oracle` agent on the 9 tasks. This tests the machine and costs no tokens.
2. Run gcode on `log-summary-date-ranges` once. This tests the adapter.
3. Run the 9 tasks once, then three times.
4. If the Mac is too slow or fails, use one of the cloud places with the same command and `-e`.

[custom-agents]: https://docs.harborframework.com/agents/custom-agents
[errors]: https://docs.harborframework.com/jobs/error-classification
[run-job]: https://docs.harborframework.com/jobs/run-a-job
[job-configs]: https://docs.harborframework.com/jobs/configs
[setup-timeout]: https://github.com/harbor-framework/harbor/blob/40e942491c849dadf9316b6e8ea66e7735ab33ad/src/harbor/agents/base.py#L65
[sysdeps]: https://github.com/harbor-framework/harbor/blob/40e942491c849dadf9316b6e8ea66e7735ab33ad/src/harbor/agents/installed/base.py#L789
[patterns]: https://github.com/harbor-framework/harbor/blob/40e942491c849dadf9316b6e8ea66e7735ab33ad/src/harbor/agents/installed/base.py#L503
[pi-pkill]: https://github.com/harbor-framework/harbor/blob/40e942491c849dadf9316b6e8ea66e7735ab33ad/src/harbor/agents/installed/pi.py#L545-L547
[prebuilt]: https://github.com/harbor-framework/harbor/blob/40e942491c849dadf9316b6e8ea66e7735ab33ad/src/harbor/environments/definition.py#L26
[deepseek-provider]: https://github.com/harbor-framework/harbor/blob/40e942491c849dadf9316b6e8ea66e7735ab33ad/src/harbor/agents/agent_auth_resolution.py#L97
[templatize]: https://github.com/harbor-framework/harbor/blob/40e942491c849dadf9316b6e8ea66e7735ab33ad/src/harbor/utils/env.py#L120
[scrub]: https://github.com/harbor-framework/harbor/blob/40e942491c849dadf9316b6e8ea66e7735ab33ad/src/harbor/trial/trial.py#L1337
[paths]: https://github.com/harbor-framework/harbor/blob/40e942491c849dadf9316b6e8ea66e7735ab33ad/src/harbor/models/trial/paths.py
[result]: https://github.com/harbor-framework/harbor/blob/40e942491c849dadf9316b6e8ea66e7735ab33ad/src/harbor/models/trial/result.py#L93
[context]: https://github.com/harbor-framework/harbor/blob/40e942491c849dadf9316b6e8ea66e7735ab33ad/src/harbor/models/agent/context.py#L21
[hub-example]: https://hub.docker.com/r/alexgshaw/headless-terminal/tags
[tb-133]: https://github.com/harbor-framework/terminal-bench-2-1/issues/133
[tb-195]: https://github.com/harbor-framework/terminal-bench-2-1/issues/195
[tb-228]: https://github.com/harbor-framework/terminal-bench-2-1/issues/228
[tb-238]: https://github.com/harbor-framework/terminal-bench-2-1/issues/238
[tb-239]: https://github.com/harbor-framework/terminal-bench-2-1/issues/239
[tb-246]: https://github.com/harbor-framework/terminal-bench-2-1/issues/246
[tb-261]: https://github.com/harbor-framework/terminal-bench-2-1/issues/261
[tb-271]: https://github.com/harbor-framework/terminal-bench-2-1/issues/271
[docker-settings]: https://docs.docker.com/desktop/settings-and-maintenance/settings/
[docker-multi]: https://docs.docker.com/build/building/multi-platform/
[hf-price]: https://huggingface.co/docs/hub/jobs-pricing
[daytona-price]: https://www.daytona.io/pricing
[e2b-price]: https://e2b.dev/pricing
[modal-price]: https://modal.com/pricing
[do-price]: https://www.digitalocean.com/pricing/droplets
[mini-trials]: https://github.com/phuryn/mini-harness/blob/main/benchmarks/terminal-bench-2.1--deepseek-v4.1-flash-1017/trials.csv
[board]: https://huggingface.co/spaces/harness-hub/harness-leaderboard
[board-data]: https://huggingface.co/buckets/harness-hub/harness-leaderboard/tree/results
[board-benchmarks]: https://huggingface.co/spaces/harness-hub/harness-leaderboard/blob/cac8a2c7e1864bc4b8dd9b9191e29ae1f7e857c1/hlb/data/benchmarks.json
[board-models]: https://huggingface.co/spaces/harness-hub/harness-leaderboard/blob/cac8a2c7e1864bc4b8dd9b9191e29ae1f7e857c1/hlb/data/models.json
[ds-anthropic]: https://api-docs.deepseek.com/guides/anthropic_api
[ds-thinking]: https://api-docs.deepseek.com/guides/thinking_mode
[ds-weights]: https://huggingface.co/deepseek-ai/DeepSeek-V4.1-Flash
[ds-news]: https://api-docs.deepseek.com/updates
[deepinfra]: https://docs.deepinfra.com/integrations/anthropic
