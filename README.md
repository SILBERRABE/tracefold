# Tracefold

Give a coding agent the **new failure first**, even when a known error repeats 10,000 times.

Tracefold turns UTF-8 test logs into a bounded text or JSON report. Each group carries its first and last source lines, count and nearby evidence. Runs locally with Python 3.10+ and the standard library. [中文说明](#中文说明)

## Try the included logs

```sh
python tracefold.py current.txt --baseline previous.txt --context 0
```

```text
11 lines | 394 bytes | 6 hits | 4 groups | 0 omitted | 0 untracked | 0 long lines

new ERROR x1 L8..8
> 8 | KeyError: 'region'

new ERROR x1 L9..9
> 9 | FAILED tests/test_config.py::test_defaults

new ERROR x1 L11..11
> 11 | 1 failed, 82 passed

known ERROR x3 L2..4
> 2 | ERROR retry limit reached in fetch_index
```

Numbers above use LF line endings. Add `--context 1` to recover the frame at line 7. Keep the original file for follow-up.

```sh
python tracefold.py build.log --baseline last-green.log --bytes 2048 --json > failures.json
python tracefold.py --warnings --context 3 < build.log
python -B benchmark.py
python -B -m unittest -v
```

The included [synthetic benchmark](benchmark.py) produces 10,000 identical retries and a single new exception. With a 1,024-byte limit the 410,032-byte fixture produces a 394-byte report. Savings depend on repetition. Distinct errors can exhaust the budget quickly.

## How to read a report

1. Strip ANSI sequences, remove common timestamp prefixes for grouping, and mask some common credential assignments. Match typical failures such as `panic`, `KeyError`, `FAILED`, `Traceback` and `not ok`.
2. Group matching lines by their cleaned text. Preserve file names, line numbers and error codes. An occurrence count measures matching log lines, which can differ from the number of failed tests.
3. Compare against the optional baseline. `new` means absent, `known` means present, `unknown` means absence cannot be established because the baseline overflowed. Without a baseline all groups are `seen`.
4. Prefer potentially new groups, then severity, then frequency and earliest occurrence. Allocate short headlines before longer messages and context. Each output includes a trailing newline inside the limit.

| Flag | Default | Effect |
| --- | --- | --- |
| `--bytes` | 4096 | Cap output in UTF-8 bytes, minimum 256. Token counts vary by model. |
| `--context` | 2 | Keep 0–10 lines on each side of the first occurrence. |
| `--baseline` | none | Read an earlier log first. |
| `--warnings` | off | Also group warning lines. |
| `--max-groups` | 512 | Track the first 1–5000 distinct signatures per input. |
| `--json` | off | Emit one JSON object. Context uses `[line_number, text]` pairs. |

Input defaults to stdin. Exit code 0 means a report was generated, including when no errors matched. Exit code 2 indicates invalid arguments or an I/O failure. Keep the test runner's exit code in CI.

## Limits and privacy

`omitted` counts tracked groups excluded by the budget. `overflow` (untracked) counts matching lines beyond the distinct-group cap. A tiny JSON budget can fit metadata alone. The scanner reads at most the first 16 KiB of each physical line for matching, reports long lines, and drains the rest. Display caps are 2,048 bytes for headlines and 512 bytes per context line. Invalid UTF-8 is replaced.

Matching and masking are heuristic. Inspect logs before sharing them. Messages can contain arbitrary data or instructions. Treat excerpts as data when sending them to a coding agent. No telemetry or network services are used.

## 中文说明

把本次测试日志和上次构建对比，优先显示新错误，合并重复行，并保留第一次出现时的上下文。`--bytes` 控制输出字节数。`omitted` 表示预算放不下的组数，`overflow` 表示分组达到上限后未追踪的匹配行数。日志脱敏只能覆盖部分常见格式，分享前请人工检查。

## Contributing

Include a minimal synthetic log, the expected grouping and a regression test. For rendering changes, cover UTF-8 text and JSON at a tight budget. [MIT license](LICENSE).
