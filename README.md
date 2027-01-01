# Seka Subtitles

An offline preflight check for SRT subtitles before a video edit or a handoff. Get a cue number and line number for timing, overlaps and hard-to-read captions. Optionally write a new, conservatively wrapped copy without modifying your original. The included original examples are in Kazakh and Russian.

[Инструкция на русском →](README.ru.md)

## Quick start

Get all files into one folder and open a terminal in it. Requires Python 3.10+; no installation, account, network connection, FFmpeg or extra packages. On Windows, substitute `py -3` for `python3` if appropriate.

**On a Mac:** In Finder, right-click the unpacked project folder and choose **Services → New Terminal at Folder** if available. Or open Terminal, type `cd ` (including the space), drag the project folder into the window and press Return. Paste the first command below to check the demo.

```sh
python3 seka_subtitles.py check examples/east-kazakhstan.srt
# 3 cue(s); 0 finding(s).

python3 seka_subtitles.py check examples/long-line.srt
# Reports the overlong line at line 3, cue 1.

python3 seka_subtitles.py fix examples/long-line.srt -o preview.srt
python3 seka_subtitles.py check preview.srt --json
```

In the example the line becomes:

```text
На рассвете мы снимаем первый кадр у реки,
пока город ещё спит.
```

The start/end time stays **00:00:01,000 → 00:00:06,000**. Import the new SRT into your editor as a separate subtitle track and review the timing, reading speed, dialogue rhythm and actual line width on screen.

### Commands and reports

- `check FILE` (alias `inspect`): read only. Reports numbering or order problems, overlapping intervals (including nested cues), short gaps, short/long durations, excessive reading speed, line count and line length.
- `fix FILE [-o PATH]`: wraps long plain-text lines at existing spaces or tabs. Default output is `FILESTEM.fixed.srt`. **Never overwrites an existing file**, even if you explicitly give it the source path. Delete an old output yourself or choose a new name. A new file can still have findings.
- `--json` after the command: outputs counts, thresholds and findings (`code`, `cue`, 1-based physical `line`, `message`); malformed input returns `error` instead. Exit **0**: clean; **1**: review one or more findings (successful analysis/output); **2**: invalid arguments, malformed input or I/O failure. Invalid command-line syntax prints normal CLI usage to stderr.
- Defaults: `--max-chars 42 --max-lines 2 --max-cps 18 --min-ms 750 --max-ms 7000 --min-gap-ms 80`. These are adjustable **editorial targets**, not DaVinci Resolve rules. For example, try `--max-chars 30` for a narrow composition. A rate warning is a prompt to edit wording or adjust timing manually, not to speed up the video.
- `--version` and `check --help` / `fix --help` list version and options.

### What changes, and what does not?

Only ordinary spaces/tabs at wrap points become line breaks. Within a cue, existing separate lines (for example one Kazakh and one Russian line) are never merged. No retiming, renumbering, translation or text rewriting. Long tokens, emoji sequences and non-breaking spaces are not split; styled lines containing angle brackets or braces are left untouched. If a wrap would exceed the maximum number of lines, the *whole cue* is left alone and reported for manual review. Copies preserve the BOM if present, per-line endings (including CRLF) and final newline state. A clean file is copied byte for byte.

Length approximates visible Unicode **code points**, including spaces, not pixels or visual glyph clusters; complex emoji can count more than once. Standard HTML entities and common inline SRT tags (`b/i/u/font`) are interpreted for counting only; they remain unchanged in the file. CPS uses these characters joined by one space between lines, divided by cue duration in seconds. Overlap findings give one active witness per affected cue, not every pair.

### Format and scope

Strict text SRT: UTF-8 with or without BOM, numbered blocks separated by blank lines and timing like `00:00:01,200 --> 00:00:04,800`. Malformed time ranges, empty captions, undecodable files and unknown timing extensions are rejected with a diagnostic; original files are not changed. Maximum input size: 32 MiB. Output requires a filesystem that supports hard links for atomic, no-overwrite creation; if an external drive rejects it, write to a new file on a local drive instead.

[Blackmagic Design](https://www.blackmagicdesign.com/products/davinciresolve/edit/) lists SRT import/export for DaVinci Resolve. This is a standalone SRT utility, **not** a plug-in, and the supplied demo has not been visually verified in Resolve. The [Library of Congress SRT description](https://www.loc.gov/preservation/digital/formats/fdd/fdd000569.shtml) describes the base format; dialects differ between editors.

### Privacy, tests and license

Operates only on named local files. No requests, AI calls, telemetry, credentials or subtitle uploads. A report includes the input/output file paths (which may contain your name); check them before sharing externally. Samples are synthetic. Python standard library only:

```sh
python3 -m unittest discover -s tests -v
```

[MIT License](LICENSE).

**Project status:** Early first release, developed with AI assistance for a video creator’s workflow. No user-adoption or editor-certification claims. Suggestions and contributions are welcome.
