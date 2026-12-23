#!/usr/bin/python3 -I
"""Static checks that keep the plugin inside the marketplace's security
rules: plain-text QML sinks, absolute argv-only processes, no shell strings,
no invisible characters, a bridge that never runs or imports what it
checks and has no network, a Turbo bridge that only talks to 127.0.0.1,
read-only IPC, a valid manifest.

    python3 -I tests/test_hardening.py
"""

import json
import pathlib
import re
import sys
import unittest

sys.dont_write_bytecode = True

ROOT = pathlib.Path(__file__).resolve().parents[1]
SKIP = {".git", "__pycache__", "node_modules"}


def sources(*suffixes, tests=True):
    for path in sorted(ROOT.rglob("*")):
        parts = set(path.relative_to(ROOT).parts)
        if not path.is_file() or path.suffix not in suffixes or SKIP & parts:
            continue
        if tests or "tests" not in parts:
            yield path


def blocks(text, type_name):
    """The body of every `TypeName {` block, braces matched."""
    for match in re.finditer(r"(?<![\w.])" + type_name + r"\s*\{", text):
        depth, i = 1, match.end()
        while depth and i < len(text):
            depth += {"{": 1, "}": -1}.get(text[i], 0)
            i += 1
        yield text.count("\n", 0, match.start()) + 1, text[match.end():i - 1]


def own_properties(body):
    """The block's text with nested child blocks removed."""
    out, depth = [], 0
    for ch in body:
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
        elif depth == 0:
            out.append(ch)
    return "".join(out)


# Built from code points so this file holds none of them itself.
INVISIBLE = re.compile("[%s]" % "".join(
    "%s-%s" % (chr(a), chr(b)) for a, b in (
        (0x061C, 0x061C), (0x200B, 0x200F), (0x202A, 0x202E), (0x2060, 0x2069), (0xFEFF, 0xFEFF),
        (0xE000, 0xF8FF), (0xF0000, 0x10FFFF),
    )
))


class Hardening(unittest.TestCase):
    def test_every_text_is_plain(self):
        missing = []
        for path in sources(".qml"):
            text = path.read_text()
            for line, body in blocks(text, "Text"):
                if "textFormat: Text.PlainText" not in own_properties(body):
                    missing.append(f"{path.relative_to(ROOT)}:{line}")
        self.assertEqual(missing, [], "Text without textFormat: Text.PlainText")

    def test_no_whole_output_collectors_or_shell_strings(self):
        for path in sources(".qml"):
            text = path.read_text()
            self.assertNotIn("StdioCollector", text, path.name)
            self.assertIsNone(re.search(r'"(?:ba)?sh"\s*,\s*"-l?c"', text), path.name)
            self.assertNotIn("bar.run(", text, path.name)

    def test_processes_start_absolute_programs(self):
        for path in sources(".qml"):
            text = path.read_text()
            for match in re.finditer(r"(?:command\s*[:=]|execDetached\()\s*\[\s*([^\],\s]+)", text):
                first = match.group(1)
                line = text.count("\n", 0, match.start()) + 1
                self.assertTrue(first.startswith('"/'), f"{path.name}:{line} starts with {first}")

    def test_python_never_uses_a_shell(self):
        for path in sources(".py", tests=False):
            text = path.read_text()
            self.assertNotIn("shell=True", text, path.name)
            self.assertNotIn("os.system(", text, path.name)
            self.assertNotIn("os.popen(", text, path.name)
            self.assertNotIn("subprocess", text, path.name)

    def test_helpers_run_isolated(self):
        for path in sources(".py", tests=False):
            first = path.read_text().splitlines()[0]
            if first.startswith("#!"):
                self.assertIn(" -I", first, path.name)

    def test_no_invisible_characters_in_code(self):
        found = []
        for path in sources(".qml", ".js", ".py", ".sh", ".mjs"):
            for n, line in enumerate(path.read_text().splitlines(), 1):
                if INVISIBLE.search(line):
                    found.append(f"{path.relative_to(ROOT)}:{n}")
        self.assertEqual(found, [], "write glyphs and controls as escapes")

    def test_bridges_never_write_into_the_plugin(self):
        for name in ("downloads.py", "turbo.py"):
            text = (ROOT / "bridge" / name).read_text()
            self.assertIn("sys.dont_write_bytecode = True", text, name)
            # Cache and state live in the XDG folders, never next to them.
            self.assertNotIn("__file__", text, name)
            for path in re.findall(r'xdg\("XDG_\w+", "([^"]+)"\)', text):
                self.assertIn(path, (".cache", ".local/state", ".local/share", ".config"), name)

    def test_bridge_never_runs_what_it_checks(self):
        text = (ROOT / "bridge" / "downloads.py").read_text()
        code = re.sub(r'r"(?:[^"\\]|\\.)*"', '""', text)   # the red-flag patterns are data
        for banned in ("subprocess", "os.exec", "os.spawn", "os.posix_spawn", "exec(", "eval(", "importlib",
                       "__import__", "runpy", "ctypes", "pickle", "extractall", ".extract(", "marshal"):
            self.assertNotIn(banned, code, banned)

    def test_bridge_has_no_network(self):
        text = (ROOT / "bridge" / "downloads.py").read_text()
        text = re.sub(r'r"(?:[^"\\]|\\.)*"', '""', text)   # the red-flag patterns are data
        for banned in ("import socket", "http.client", "urlopen", "urllib.request", "requests"):
            self.assertNotIn(banned, text, banned)

    def test_reads_are_capped(self):
        for name in ("downloads.py", "turbo.py"):
            for line in (ROOT / "bridge" / name).read_text().splitlines():
                if re.search(r"\.read\(\s*\)", line):
                    self.fail("uncapped read in %s: %s" % (name, line.strip()))

    def test_turbo_only_talks_to_aria2_on_localhost(self):
        text = (ROOT / "bridge" / "turbo.py").read_text()
        hosts = re.findall(r"HTTPConnection\(([^,]+),", text)
        self.assertEqual(hosts, ['"127.0.0.1"'])
        for banned in ("urlopen", "urllib.request", "HTTPSConnection", "import socket", "requests", "rpc-listen-all=true",
                       "exec(", "eval(", "os.exec", "os.spawn", "os.posix_spawn", "pickle", "marshal", "importlib"):
            self.assertNotIn(banned, text, banned)
        self.assertIn('"rpc-listen-all=false"', text)
        # The secret file is private, and the secret never rides a command line.
        self.assertIn("write_file(conf_path(), conf_text(folder, port, secret), 0o600)", text)
        service = (ROOT / "Service.qml").read_text()
        self.assertIn('command: ["/usr/bin/wl-copy"]', service)
        for path in sources(".qml"):
            argv = re.findall(r'\["/usr/bin/wl-copy"[^\]]*\]', path.read_text())
            self.assertFalse([a for a in argv if re.search(r"secret|pendingCopy", a, re.I)], path.name)

    def test_ipc_only_reads(self):
        text = (ROOT / "Panel.qml").read_text()
        handlers = list(blocks(text, "IpcHandler"))
        self.assertEqual(len(handlers), 1)
        methods = re.findall(r"function (\w+)\(", handlers[0][1])
        self.assertEqual(sorted(methods), ["check", "close", "open", "status", "toggle", "turbo"])
        # check and turbo only read: they ask the Service and nothing else.
        body = handlers[0][1]
        for banned in ("moveFile", "trashFile", "execDetached", "openFile", "requestOpen", "turboCommand", "turboDo",
                       "setupTurbo", "startTurbo", "copySecret", "cancelTurbo"):
            self.assertNotIn(banned, body, banned)

    def test_nothing_runnable_reaches_xdg_open_unchecked(self):
        text = (ROOT / "Panel.qml").read_text()
        # Every xdg-open of a file sits behind bridge identity + fresh
        # classification verification (onOpenVerified -> verifiedPath); the
        # folder itself and the add-on's fixed page are the only other targets.
        for match in re.finditer(r'"/usr/bin/xdg-open",\s*([^\]]+)\]', text):
            self.assertIn(match.group(1).strip(), ("verifiedPath", "dir", "root.scan.dir", "D.ADDON_URL", "D.CHROME_ADDON_URL"), match.group(0))
        open_fn = re.search(r"function openFile\(f\)\s*\{(.*?)\n  \}", text, re.S)
        self.assertIsNotNone(open_fn)
        self.assertIn("service.requestOpen(f)", open_fn.group(1))
        self.assertNotIn("execDetached", open_fn.group(1))
        js = (ROOT / "Downloads.js").read_text()
        self.assertIn('var ADDON_URL = "https://addons.mozilla.org/firefox/addon/aria2-extension/"', js)
        self.assertIn('var CHROME_ADDON_URL = "https://chromewebstore.google.com/detail/hnenidncmoeebipinjdfniagjnfjbapi"', js)
        self.assertIn('"/usr/bin/less", "-L", "--", verifiedPath', text)

    def test_manifest(self):
        manifest = json.loads((ROOT / "manifest.json").read_text())
        self.assertRegex(manifest["version"], r"^\d+\.\d+\.\d+$")
        self.assertEqual(manifest["id"], "auxxed.downloads")
        for entry in manifest["entryPoints"].values():
            self.assertTrue((ROOT / entry).is_file(), entry)
        panel = (ROOT / "Panel.qml").read_text()
        self.assertIn('moduleName: "' + manifest["id"] + '"', panel)

    def test_no_agent_files_or_dev_junk(self):
        for name in ("AGENTS.md", "CLAUDE.md", ".claude", ".codex", ".agents", ".gemini", "__pycache__"):
            self.assertFalse((ROOT / name).exists(), name)
        for path in ROOT.rglob("*"):
            if ".git" in path.relative_to(ROOT).parts or not path.is_file():
                continue
            self.assertLess(path.stat().st_size, 512 * 1024, path.name)

    def test_no_bare_color_or_duration_literals(self):
        bare_color = []
        bare_duration = []
        for path in sources(".qml"):
            text = path.read_text()
            for n, line in enumerate(text.splitlines(), 1):
                code = line.split("//", 1)[0]
                if re.search(r"(?<![\w.])Color\.[a-z]", code):
                    bare_color.append(f"{path.relative_to(ROOT)}:{n}")
                if re.search(r"\bduration\s*:\s*\d+\b", code):
                    bare_duration.append(f"{path.relative_to(ROOT)}:{n}")
        self.assertEqual(bare_color, [], "qualify Color.* with Commons.Color.* for Qt 6.12")
        self.assertEqual(bare_duration, [], "wrap animation durations in Style.duration(...)")


if __name__ == "__main__":
    unittest.main()
