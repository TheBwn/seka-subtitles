import codecs
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import seka_subtitles as s


def block(n=1, start="00:00:00,000", end="00:00:03,000", body="Субтитры"):
    return f"{n}\n{start} --> {end}\n{body}"


def diagnostics(text, rules=s.Rules()):
    rows, cues, _ = s.parse(text.encode())
    return s.audit(rows, cues, rules)


def cli(*args):
    return subprocess.run([sys.executable, str(ROOT/"seka_subtitles.py"), *map(str, args)],
                          capture_output=True, text=True, encoding="utf-8", check=False)


class ParserTests(unittest.TestCase):
    def test_clean_demo(self):
        f = ROOT/"examples/east-kazakhstan.srt"
        p = cli("inspect", f, "--json")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout)["cues"], 3)

    def test_strict_timestamps_and_missing_text(self):
        for stamp in ["00:60:00,000", "00:00:60,000", "00:00:00.001", "0:00:00,000", "00:00:00,00"]:
            with self.subTest(stamp=stamp):
                with self.assertRaises(s.Problem) as cm:
                    s.parse(block(start=stamp).encode())
                self.assertEqual((cm.exception.code, cm.exception.line), ("invalid_timing", 2))
        for end in ("00:00:00,000", "00:00:00,001"):
            with self.assertRaisesRegex(s.Problem, "later than start"):
                s.parse(block(start="00:00:00,001", end=end).encode())
        with self.assertRaisesRegex(s.Problem, "no subtitle text"):
            s.parse(block(body=" ").encode())

    def test_malformed_boundaries_and_indices(self):
        for text, code in [(block(n="one"), "invalid_index"), ("3", "missing_timing"),
                           ("\r\n ", "empty_file"), (block()+"\n"+block(2), "unexpected_timing")]:
            with self.subTest(text=text):
                with self.assertRaises(s.Problem) as cm:
                    s.parse(text.encode())
                self.assertEqual(cm.exception.code, code)

    def test_rejects_bad_bytes(self):
        for data in [b"\xff\xff", b"\x00a"]:
            with self.assertRaises(s.Problem) as cm:
                s.parse(data)
            self.assertEqual(cm.exception.code, "encoding")

    def test_overlaps_nesting_gap_out_of_order_and_numbering(self):
        source = "\n\n".join([block(end="00:00:10,000"),
                              block(3, "00:00:05,000", "00:00:06,000"),
                              block(2, "00:00:03,000", "00:00:04,000"),
                              block(4, "00:00:10,010", "00:00:12,000")])
        found = diagnostics(source)
        self.assertEqual({x["cue"] for x in found if x["code"]=="overlap"}, {2, 3})
        self.assertEqual({x["related_cue"] for x in found if x["code"]=="overlap"}, {1})
        self.assertEqual([x["overlap_ms"] for x in found if x["code"]=="overlap"], [1000, 1000])
        self.assertTrue({"short_gap", "out_of_order", "numbering", "duration"} <= {x["code"] for x in found})

    def test_speed_lines_duration_and_markup(self):
        items = diagnostics(block(end="00:00:00,500", body="<i>Свет</i> &amp; тень\nраз\nдва"),
                            s.Rules(max_chars=8, max_cps=10))
        self.assertEqual({x["code"] for x in items}, {"line_length", "line_count", "reading_speed", "duration"})
        self.assertEqual(s.width("<i>Свет</i> &amp; тень"), len("Свет & тень"))

    def test_inclusive_thresholds(self):
        text = block(end="00:00:01,000", body="1234567890")+"\n\n"+block(2, "00:00:01,080", "00:00:02,080", "Й")
        self.assertEqual(diagnostics(text, s.Rules(max_chars=10, max_cps=10, min_ms=1000, max_ms=1000)), [])


class FixTests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.f = Path(d.name)/"съёмка.srt"
        self.o = self.f.with_name("out.srt")

    def fix(self, *opts):
        return cli("fix", self.f, "-o", self.o, "--json", *opts)

    def test_cyrillic_emoji_bom_crlf_and_no_final_newline(self):
        body = "ӘҒҚҢӨҰҮҺІ Ёжик Й 👩🏽‍💻 &amp; Абай"
        original = codecs.BOM_UTF8 + block(body=body).replace("\n", "\r\n").encode()
        self.f.write_bytes(original)
        p = self.fix("--max-chars", 18)
        self.assertEqual(p.returncode, 0, p.stdout+p.stderr)
        self.assertEqual(json.loads(p.stdout)["line_breaks_added"], 1)
        out = self.o.read_bytes()
        self.assertEqual(original, self.f.read_bytes())
        self.assertTrue(out.startswith(codecs.BOM_UTF8))
        self.assertFalse(out.endswith(b"\n"))
        lines = out.decode("utf-8-sig").split("\r\n")
        self.assertEqual(" ".join(lines[2:]), body)
        self.assertIn("👩🏽‍💻", out.decode())
        self.assertNotIn(b"\n", out.replace(b"\r\n", b""))

    def test_two_line_dialogue_byte_for_byte(self):
        data = block(body="— Қалайсың?\n— Всё хорошо!").replace("\n", "\r\n").encode()
        self.f.write_bytes(data)
        self.assertEqual(self.fix().returncode, 0)
        self.assertEqual(self.o.read_bytes(), data)

    def test_excess_wrap_or_styling_never_destructively_fixes(self):
        for body in ["один два три четыре пять шесть семь", "<font color='blue'>слова и свет</font>",
                     "оченьдлинноеслово", "қазақ\u00a0тілі"]:
            with self.subTest(body=body):
                original = block(body=body).encode()
                self.f.write_bytes(original)
                p = self.fix("--max-chars", 5)
                self.assertEqual(p.returncode, 1, p.stdout)
                self.assertEqual(self.o.read_bytes(), original)
                self.o.unlink()

    def test_refuses_existing_output_including_input(self):
        data = block().encode()
        self.f.write_bytes(data)
        self.o.write_bytes(b"precious")
        for target in (self.o, self.f):
            p = cli("fix", self.f, "-o", target, "--json")
            self.assertEqual(p.returncode, 2)
            self.assertEqual(json.loads(p.stdout)["error"]["code"], "output_exists")
        self.assertEqual(self.o.read_bytes(), b"precious")
        self.assertEqual(self.f.read_bytes(), data)

    def test_refuses_link_target(self):
        self.f.write_text(block(), encoding="utf-8")
        try:
            os.symlink(self.f, self.o)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks unavailable")
        self.assertEqual(json.loads(self.fix().stdout)["error"]["code"], "output_exists")

    def test_malformed_never_creates_output(self):
        self.f.write_bytes(b"1\n00:60:00,000 --> 00:00:01,000\nabc")
        p = self.fix()
        self.assertEqual(p.returncode, 2)
        self.assertEqual(json.loads(p.stdout)["error"]["line"], 2)
        self.assertFalse(self.o.exists())

    def test_invalid_rules(self):
        self.f.write_text(block(), encoding="utf-8")
        for opts in [("--max-cps", "nan"), ("--min-ms", "8000"), ("--max-chars", "0")]:
            p = self.fix(*opts)
            self.assertEqual(p.returncode, 2, p.stdout)
            self.assertEqual(json.loads(p.stdout)["error"]["code"], "invalid_rules")
            self.assertFalse(self.o.exists())

    def test_default_output_and_missing_input(self):
        p = cli("check", self.f, "--json")
        self.assertEqual((p.returncode, json.loads(p.stdout)["error"]["code"]), (2, "io_error"))
        self.f.write_text(block(), encoding="utf-8")
        p = cli("fix", self.f)
        self.assertEqual(p.returncode, 0)
        self.assertTrue(self.f.with_suffix(".fixed.srt").exists())


if __name__ == "__main__":
    unittest.main()
