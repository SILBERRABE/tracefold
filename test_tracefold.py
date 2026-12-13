import io
import json
from pathlib import Path
import subprocess
import sys
import unittest

from tracefold import MAX_LINE, clean, render, scan_log

HERE = Path(__file__).resolve().parent


def scan(text, **kwargs):
    return scan_log(io.BytesIO(text.encode()), **kwargs)


def report(text, *, baseline=None, budget=4096, **kwargs):
    return json.loads(render(scan(text, **kwargs), budget, True, baseline))


class TraceTests(unittest.TestCase):
    def test_duplicates_keep_first_context(self):
        result = report("begin\n[11:12:13] error: bad\nretry\n11:12:14 error: bad\nstop", context=1)
        self.assertEqual(result["groups"], 1)
        item, = result["items"]
        self.assertEqual(item["count"], 2)
        self.assertEqual((item["first"], item["last"]), (2, 4))
        self.assertEqual(item["before"], [[1, "begin"]])
        self.assertEqual(item["after"], [[3, "retry"]])

    def test_nested_context(self):
        a, b = report("error a\nerror b\nend", context=2)["items"]
        self.assertEqual(a["after"], [[2, "error b"], [3, "end"]])
        self.assertEqual(b["before"], [[1, "error a"]])
        self.assertEqual(b["after"], [[3, "end"]])

    def test_timestamp_not_file_location(self):
        log = "2026-11-21T00:00:05.141Z error main.py:31\n00:00:01 error main.py:31\nerror main.py:32"
        self.assertEqual(report(log)["groups"], 2)

    def test_baseline_first(self):
        data = report("panic: old\npanic: old\nerror: new", baseline=scan("panic: old"))
        self.assertEqual([g["status"] for g in data["items"]], ["new", "known"])

    def test_partial_baseline(self):
        old = scan("FAIL a\nFAIL b", max_groups=1)
        data = report("FAIL b\nFAIL a", baseline=old)
        self.assertTrue(data["baseline_partial"])
        self.assertEqual([g["status"] for g in data["items"]], ["unknown", "known"])

    def test_cap(self):
        data = report("FAIL a\nFAIL b\nFAIL c\nFAIL a", max_groups=1)
        self.assertEqual((data["groups"], data["overflow"], data["matches"]), (1, 2, 4))
        self.assertEqual(data["items"][0]["count"], 2)

    def test_warnings_and_zero(self):
        sample = "warning: deprecated\n0 failed, 0 errors, 0 warnings\nok"
        self.assertEqual(report(sample)["matches"], 0)
        self.assertEqual(report(sample, warnings=True)["matches"], 1)

    def test_clean(self):
        text = '\x1b[31merror\x1b[0m password="two words" token=x Authorization: Bearer DEMO'
        self.assertEqual(clean(text), "error password=[redacted] token=[redacted] Authorization: [redacted]")
        self.assertNotIn("demo", clean('{"api_key": "demo"}'))

    def test_redaction_in_context(self):
        data = report("Bearer demo_1\nerror failure\nsecret=demo_2")
        self.assertNotIn("demo", json.dumps(data))

    def test_long_line_and_invalid_utf8(self):
        raw = b"error: \xff" + b"x" * (MAX_LINE * 5) + b"\nERROR second\r\n"
        result = json.loads(render(scan_log(io.BytesIO(raw)), as_json=True))
        self.assertEqual(result["bytes"], len(raw))
        self.assertEqual((result["long_lines"], result["lines"]), (1, 2))
        self.assertEqual(result["items"][1]["first"], 2)

    def test_budget_matrix(self):
        data = scan(("context\\\n" + "\n".join(f'ERROR "{i}" ' + "日🚲\\" * 100 for i in range(17))) * 2)
        for limit in [256, 257, 325, 500, 513, 2048, 4096, 8192, 65000]:
            for as_json in (True, False):
                buf = render(data, limit, as_json)
                self.assertLessEqual(len(buf), limit)
                self.assertTrue(buf.decode().endswith("\n"))
                if as_json:
                    result = json.loads(buf)
                    self.assertEqual(len(result["items"]) + result["omitted"], len(data.groups))

    def test_empty(self):
        self.assertEqual(report("")["items"], [])
        self.assertEqual(report("all passed")["matches"], 0)
        with self.assertRaises(ValueError):
            render(scan(""), 12)

    def test_cli_stdin(self):
        run = subprocess.run([sys.executable, str(HERE / "tracefold.py"), "--json",
                              "--bytes", "512", "--baseline", str(HERE / "previous.txt")],
                             input=(HERE / "current.txt").read_bytes(), capture_output=True, check=True)
        self.assertLessEqual(len(run.stdout), 512)
        self.assertEqual(json.loads(run.stdout)["items"][0]["first"], 8)

    def test_cli_invalid(self):
        run = subprocess.run([sys.executable, str(HERE / "tracefold.py"), "--context", "-1"],
                             capture_output=True)
        self.assertEqual(run.returncode, 2)


if __name__ == "__main__":
    unittest.main()
