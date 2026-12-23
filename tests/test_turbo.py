#!/usr/bin/python3 -I
"""Unit tests for bridge/turbo.py, against a fake aria2 that answers
JSON-RPC on 127.0.0.1. Nothing is downloaded and aria2 need not be
installed. The config, state and unit go to temporary XDG folders.

    python3 -I tests/test_turbo.py
"""

import sys

# The shell reloads the plugin whenever its folder changes.
sys.dont_write_bytecode = True

import http.server  # noqa: E402
import importlib.util  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import pathlib  # noqa: E402
import select  # noqa: E402
import shutil  # noqa: E402
import stat  # noqa: E402
import subprocess  # noqa: E402
import tempfile  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
import unittest  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[1]
BRIDGE = ROOT / "bridge" / "turbo.py"


def load():
    spec = importlib.util.spec_from_file_location("turbo_bridge", BRIDGE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


tb = load()

GID = "2089b05ecca3d829"
GID2 = "d270c8a0b4e7f6a1"
SECRET_URL = "https://files.example.net/dl/SECRETTOKEN123/game.rar"


class Fault(Exception):
    pass


class FakeAria2:
    """Just enough of aria2's RPC: downloads held in a dict."""

    def __init__(self, secret):
        self.secret = secret
        self.downloads = {}
        self.globals = {"dir": "/nowhere", "user-agent": "aria2/1.37.0"}
        self.calls = []
        self.added = 0
        fake = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                try:
                    if body["method"] == "system.multicall":
                        result = []
                        for c in body["params"][0]:
                            try:
                                result.append([fake.handle(c["methodName"], c["params"])])
                            except Fault as f:
                                result.append({"code": 1, "message": str(f)})
                        reply = {"id": body["id"], "jsonrpc": "2.0", "result": result}
                    else:
                        reply = {"id": body["id"], "jsonrpc": "2.0", "result": fake.handle(body["method"], body["params"])}
                    code = 200
                except Fault as f:
                    reply, code = {"id": body["id"], "jsonrpc": "2.0", "error": {"code": 1, "message": str(f)}}, 400
                data = json.dumps(reply).encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def add(self, gid, status="active", total=10 << 30, done=0, speed=0, conns=8, path="", uri=SECRET_URL,
            options=None, error="", torrent=False):
        d = {"gid": gid, "status": status, "totalLength": str(total), "completedLength": str(done),
             "downloadSpeed": str(speed), "connections": str(conns),
             "files": [{"path": path, "uris": [{"uri": uri, "status": "used"}]}],
             "options": dict({"split": "8", "max-connection-per-server": "8"}, **(options or {}))}
        if error:
            d["errorCode"], d["errorMessage"] = "22", error
        if torrent:
            d["bittorrent"] = {"info": {"name": "linux.iso"}}
        self.downloads[gid] = d
        return d

    def view(self, d, keys):
        return {k: v for k, v in d.items() if k != "options" and (not keys or k in keys)}

    def handle(self, method, params):
        if not params or params[0] != "token:" + self.secret:
            raise Fault("Unauthorized")
        method, args = method[len("aria2."):], params[1:]
        self.calls.append((method, args))
        ds = self.downloads
        if method == "tellActive":
            return [self.view(d, args[0] if args else None) for d in ds.values() if d["status"] == "active"]
        if method == "tellWaiting":
            return [self.view(d, args[2]) for d in ds.values() if d["status"] in ("waiting", "paused")]
        if method == "tellStopped":
            # As aria2 does it: oldest first from offset, or with a negative
            # offset counted from the end and newest first.
            stopped = [d for d in ds.values() if d["status"] in ("error", "complete", "removed")]
            offset, num = args[0], args[1]
            if offset < 0:
                stopped, offset = stopped[::-1], -offset - 1
            return [self.view(d, args[2]) for d in stopped[offset:offset + num]]
        if method == "getGlobalStat":
            return {"downloadSpeed": str(sum(int(d["downloadSpeed"]) for d in ds.values())), "numActive": "1"}
        if method == "getVersion":
            return {"version": "1.37.0", "enabledFeatures": []}
        if method == "changeGlobalOption":
            self.globals.update(args[0])
            return "OK"
        if method != "addUri" and args and args[0] not in ds:
            raise Fault("GID %s is not found" % args[0])
        if method == "getOption":
            return dict(self.globals, **ds[args[0]]["options"])
        if method == "changeOption":
            ds[args[0]]["options"].update(args[1])
            return "OK"
        if method == "tellStatus":
            return self.view(ds[args[0]], args[1] if len(args) > 1 else None)
        if method == "pause":
            ds[args[0]]["status"] = "paused"
            return args[0]
        if method == "unpause":
            ds[args[0]]["status"] = "waiting"
            return args[0]
        if method == "forceRemove":
            ds[args[0]]["status"] = "removed"
            return args[0]
        if method == "removeDownloadResult":
            if ds[args[0]]["status"] in ("active", "waiting", "paused"):
                raise Fault("Could not remove download result of GID#%s" % args[0])
            del ds[args[0]]
            return "OK"
        if method == "getUris":
            # aria2 keeps no URI list for a download that has stopped.
            if ds[args[0]]["status"] in ("error", "complete", "removed"):
                raise Fault("No URI data is available for GID#%s" % args[0])
            return ds[args[0]]["files"][0]["uris"]
        if method == "addUri":
            self.added += 1
            gid = "%016x" % (0xabc000 + self.added)
            d = self.add(gid, status="waiting", uri=args[0][0], options=args[1] if len(args) > 1 else {})
            d["options"]["header"] = "\n".join(d["options"].get("header", [])) if isinstance(
                d["options"].get("header"), list) else d["options"].get("header", "")
            return gid
        raise Fault("No such method: " + method)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="auxxed-turbo-test-")
        self.dir = os.path.join(self.tmp, "Downloads")
        os.mkdir(self.dir)
        self.env = {
            "XDG_STATE_HOME": os.path.join(self.tmp, "state"),
            "XDG_CONFIG_HOME": os.path.join(self.tmp, "config"),
            "XDG_CACHE_HOME": os.path.join(self.tmp, "cache"),
            "HOME": self.tmp,
        }
        self.saved = {k: os.environ.get(k) for k in self.env}
        os.environ.update(self.env)
        ini = os.path.join(self.tmp, "application.ini")
        with open(ini, "w") as fh:
            fh.write("[App]\nVendor=Mozilla\nName=Firefox\nVersion=158.0.1\n")
        self.saved_ini, tb.FIREFOX_INI = tb.FIREFOX_INI, ini
        self.fake = None

    def tearDown(self):
        if self.fake:
            self.fake.close()
        tb.FIREFOX_INI = self.saved_ini
        for k, v in self.saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self.tmp, ignore_errors=True)

    def setup_turbo(self):
        result = tb.cmd_setup(["--dir", self.dir])
        self.assertTrue(result["ok"], result)
        return tb.read_conf()

    def running(self):
        """Set up, then point the config at a fake aria2."""
        conf = self.setup_turbo()
        self.fake = FakeAria2(conf["secret"])
        path = tb.conf_path()
        text = pathlib.Path(path).read_text().replace("rpc-listen-port=6800", "rpc-listen-port=%d" % self.fake.port)
        pathlib.Path(path).write_text(text)
        return self.fake

    def put(self, name, data=b"x"):
        path = os.path.join(self.dir, name)
        with open(path, "wb") as fh:
            fh.write(data)
        return path


class Setup(Base):
    def test_writes_a_private_config_session_and_unit(self):
        result = tb.cmd_setup(["--dir", self.dir])
        self.assertTrue(result["ok"])
        self.assertTrue(result["fresh"])
        conf = tb.read_conf()
        self.assertEqual(conf["port"], 6800)
        self.assertEqual(conf["dir"], os.path.realpath(self.dir))
        self.assertRegex(conf["secret"], r"^[A-Za-z0-9_-]{40,}$")
        for path in (tb.conf_path(), tb.session_path()):
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600, path)
        self.assertEqual(stat.S_IMODE(os.stat(tb.state_dir()).st_mode), 0o700)
        text = pathlib.Path(tb.conf_path()).read_text()
        self.assertIn("rpc-listen-all=false", text)
        self.assertIn("user-agent=Mozilla/5.0 (X11; Linux x86_64; rv:158.0) Gecko/20100101 Firefox/158.0", text)
        self.assertIn("input-file=" + tb.session_path(), text)
        unit = pathlib.Path(tb.unit_dir(), tb.UNIT).read_text()
        self.assertIn('ExecStart=/usr/bin/aria2c "--conf-path=%s"' % tb.conf_path(), unit)
        self.assertIn("WantedBy=default.target", unit)
        self.assertNotIn(conf["secret"], unit)

    def test_running_again_keeps_the_secret_and_port(self):
        first = self.setup_turbo()
        text = pathlib.Path(tb.conf_path()).read_text().replace("rpc-listen-port=6800", "rpc-listen-port=6811")
        pathlib.Path(tb.conf_path()).write_text(text)
        again = tb.cmd_setup(["--dir", self.dir])
        self.assertFalse(again["fresh"])
        conf = tb.read_conf()
        self.assertEqual(conf["secret"], first["secret"])
        self.assertEqual(conf["port"], 6811)

    def test_refuses_a_missing_folder(self):
        self.assertFalse(tb.cmd_setup(["--dir", os.path.join(self.tmp, "nope")])["ok"])
        self.assertFalse(tb.cmd_setup([])["ok"])
        self.assertIsNone(tb.read_conf())

    def test_secret(self):
        self.assertFalse(tb.cmd_secret([])["ok"])
        conf = self.setup_turbo()
        self.assertEqual(tb.cmd_secret([]), {"ok": True, "secret": conf["secret"]})

    def test_a_tampered_config_is_ignored(self):
        self.setup_turbo()
        text = pathlib.Path(tb.conf_path()).read_text()
        pathlib.Path(tb.conf_path()).write_text(text.replace("rpc-listen-port=6800", "rpc-listen-port=80"))
        self.assertIsNone(tb.read_conf())
        pathlib.Path(tb.conf_path()).write_text(text.replace("rpc-secret=", "rpc-secret=x;"))
        self.assertIsNone(tb.read_conf())

    def test_firefox_version_falls_back(self):
        tb.FIREFOX_INI = os.path.join(self.tmp, "missing.ini")
        self.assertIn("Firefox/140.0", tb.firefox_ua())


class Tuning(unittest.TestCase):
    def test_climbs_while_it_pays_then_keeps_the_fewest_close_to_best(self):
        self.assertEqual(tb.next_trial({8: 30}, 8), 12)
        self.assertEqual(tb.next_trial({8: 30, 12: 40}, 8), 16)
        self.assertIsNone(tb.next_trial({8: 30, 12: 40, 16: 44}, 8))
        self.assertEqual(tb.pick({8: 30, 12: 40, 16: 44}), 12)

    def test_a_step_up_that_does_not_pay_tries_one_down(self):
        self.assertEqual(tb.next_trial({8: 30, 12: 33}, 8), 4)
        self.assertIsNone(tb.next_trial({8: 30, 12: 33, 4: 29}, 8))
        self.assertEqual(tb.pick({8: 30, 12: 33, 4: 29}), 8)
        self.assertEqual(tb.pick({8: 30, 12: 31, 4: 30}), 4)

    def test_at_the_top_it_only_looks_down(self):
        self.assertEqual(tb.next_trial({16: 50}, 16), 12)
        self.assertIsNone(tb.next_trial({16: 50, 12: 20}, 16))
        self.assertEqual(tb.pick({16: 50, 12: 20}), 16)
        self.assertEqual(tb.next_trial({2: 5}, 2), 4)
        self.assertIsNone(tb.next_trial({2: 5, 4: 5.1}, 2))

    def test_levels(self):
        self.assertEqual(tb.step_up(8), 12)
        self.assertIsNone(tb.step_up(16))
        self.assertEqual(tb.step_down(8), 4)
        self.assertIsNone(tb.step_down(2))
        self.assertEqual(tb.snap(10), 8)
        self.assertEqual(tb.snap(1), 2)


class Simulated:
    """A download whose speed depends on its connection count."""

    def __init__(self, rates, total=40 << 30, host="files.example.net", gid=GID):
        self.rates, self.total, self.done, self.level = rates, total, 0, 8
        self.host, self.gid = host, gid

    def row(self, status="active"):
        return {"gid": self.gid, "host": self.host, "status": status, "total": self.total, "done": self.done,
                "speed": 0, "conns": self.level, "torrent": False, "http": True, "error": ""}

    def run(self, tuner, seconds, start=0.0):
        actions = []
        for s in range(seconds):
            now = start + s
            for gid, level in tuner.tick(now, [self.row()], {self.gid: self.level}):
                actions.append((now, level))
                self.level = level
            self.done += self.rates[self.level]
        return actions


class TunerTicks(unittest.TestCase):
    MB = 1 << 20

    def test_a_new_host_is_tuned_and_learned(self):
        sim = Simulated({2: 5 * self.MB, 4: 10 * self.MB, 8: 30 * self.MB, 12: 40 * self.MB, 16: 44 * self.MB})
        tuner = tb.Tuner({})
        actions = sim.run(tuner, 120)
        self.assertEqual([lvl for _, lvl in actions], [12, 16, 12])
        t = tuner.tracks[GID]
        self.assertEqual(t.phase, "settled")
        self.assertEqual(t.level, 12)
        self.assertEqual(tuner.hosts["files.example.net"]["conns"], 12)
        self.assertTrue(tuner.dirty)
        # Each trial is a warm-up and a window.
        self.assertEqual(actions[1][0] - actions[0][0], tb.WARMUP_S + tb.WINDOW_S)

    def test_a_learned_host_starts_where_it_ended(self):
        sim = Simulated({4: 10 * self.MB, 8: 30 * self.MB, 12: 40 * self.MB, 16: 41 * self.MB})
        tuner = tb.Tuner({"files.example.net": {"conns": 12, "rate": 1, "at": 1, "n": 1}})
        actions = sim.run(tuner, 120)
        self.assertEqual(actions[0], (0, 12))
        self.assertTrue(tuner.tracks[GID].learned)
        self.assertEqual(tuner.tracks[GID].level, 12)
        self.assertEqual(tuner.hosts["files.example.net"]["n"], 2)

    def test_small_files_and_torrents_are_left_alone(self):
        tuner = tb.Tuner({})
        small = Simulated({8: self.MB}, total=50 << 20)
        self.assertEqual(small.run(tuner, 60), [])
        self.assertEqual(tuner.tracks[GID].phase, "off")
        tuner = tb.Tuner({})
        row = dict(Simulated({8: 1}).row(), torrent=True)
        self.assertEqual(tuner.tick(0, [row], {GID: 8}), [])
        self.assertEqual(tuner.tracks[GID].phase, "off")

    def test_nothing_is_measured_while_two_run(self):
        a = Simulated({8: 30 * self.MB, 12: 60 * self.MB})
        b = Simulated({8: 30 * self.MB}, gid=GID2)
        tuner = tb.Tuner({})
        for s in range(60):
            self.assertEqual(tuner.tick(s, [a.row(), b.row()], {GID: 8, GID2: 8}), [])
            a.done += a.rates[8]
            b.done += b.rates[8]
        self.assertEqual(tuner.tracks[GID].trials, {})
        self.assertEqual(tuner.tracks[GID].note, "waiting to run alone")

    def test_a_nearly_done_download_settles_at_once(self):
        sim = Simulated({8: 30 * self.MB, 12: 60 * self.MB}, total=(30 * 25 + 40 * 30) * self.MB)
        tuner = tb.Tuner({})
        self.assertEqual(sim.run(tuner, 40), [])
        self.assertEqual(tuner.tracks[GID].phase, "settled")
        self.assertEqual(tuner.hosts["files.example.net"]["conns"], 8)

    def test_finished_downloads_are_forgotten(self):
        sim = Simulated({8: 30 * self.MB})
        tuner = tb.Tuner({})
        sim.run(tuner, 5)
        tuner.tick(6, [], {})
        self.assertEqual(tuner.tracks, {})

    def test_a_restarted_watcher_carries_on_where_it_was(self):
        rates = {4: 10 * self.MB, 8: 30 * self.MB, 12: 40 * self.MB, 16: 44 * self.MB}
        sim = Simulated(rates)
        first = tb.Tuner({})
        self.assertEqual([lvl for _, lvl in sim.run(first, 25)], [12])
        saved = json.loads(json.dumps(first.state()))      # through tracks.json
        self.assertEqual(saved[GID]["tried"], [[8, 30 * self.MB]])
        # The shell restarts: a new tuner, aria2 still running 12.
        second = tb.Tuner({}, saved)
        actions = sim.run(second, 100, start=1000.0)
        self.assertEqual([lvl for _, lvl in actions], [16, 12])
        t = second.tracks[GID]
        self.assertEqual(sorted(t.trials), [8, 12, 16])
        self.assertEqual(t.phase, "settled")
        self.assertEqual(second.hosts["files.example.net"]["conns"], 12)

    def test_a_settled_download_stays_settled_after_a_restart(self):
        sim = Simulated({4: 10 * self.MB, 8: 30 * self.MB, 12: 40 * self.MB, 16: 44 * self.MB})
        first = tb.Tuner({})
        sim.run(first, 120)
        self.assertEqual(first.tracks[GID].phase, "settled")
        second = tb.Tuner({}, json.loads(json.dumps(first.state())))
        self.assertEqual(sim.run(second, 60, start=500.0), [])
        self.assertEqual(second.tracks[GID].phase, "settled")
        self.assertEqual(second.tracks[GID].level, 12)

    def test_saved_progress_for_another_host_is_ignored(self):
        sim = Simulated({8: 30 * self.MB, 12: 40 * self.MB})
        saved = {GID: {"host": "other.example", "start": 16, "learned": True, "phase": "settled", "tried": [[16, 1]]}}
        tuner = tb.Tuner({}, saved)
        sim.run(tuner, 2)
        self.assertEqual(tuner.tracks[GID].start, 8)
        self.assertEqual(tuner.tracks[GID].phase, "warm")

    def test_hosts_are_stamped_with_the_wall_clock(self):
        tuner = tb.Tuner({})
        tuner.learn("a.example", 8, 1)
        self.assertLess(abs(tuner.hosts["a.example"]["at"] - time.time()), 5)

    def test_host_memory_is_capped(self):
        hosts = {"h%d.example" % i: {"conns": 8, "rate": 1, "at": i, "n": 1} for i in range(tb.HOSTS_MAX)}
        tuner = tb.Tuner(hosts)
        tuner.learn("new.example", 12, 5, 10 ** 9)
        self.assertEqual(len(tuner.hosts), tb.HOSTS_MAX)
        self.assertNotIn("h0.example", tuner.hosts)
        self.assertIn("new.example", tuner.hosts)


class Watching(Base):
    def test_not_set_up(self):
        snap = tb.Watch().poll()
        self.assertFalse(snap["configured"])
        self.assertFalse(snap["running"])
        self.assertEqual(snap["downloads"], [])

    def test_set_up_but_not_running(self):
        self.setup_turbo()
        snap = tb.Watch().poll()
        self.assertTrue(snap["configured"])
        self.assertFalse(snap["running"])
        self.assertEqual(snap["port"], 6800)

    def test_a_wrong_secret_reads_as_an_error(self):
        fake = self.running()
        fake.secret = "somethingelse-entirely-different"
        snap = tb.Watch().poll()
        self.assertFalse(snap["running"])
        self.assertEqual(snap["error"], "Unauthorized")

    def test_downloads_are_listed_without_their_links(self):
        fake = self.running()
        part = self.put("game.rar")
        self.put("game.rar.aria2")
        fake.add(GID, total=1000, done=250, speed=50, conns=12, path=part,
                 options={"header": "Referer: https://site.example/page\nCookie: sid=abc;"})
        fake.add(GID2, status="error", path=os.path.join(self.dir, "other.zip"), error="Resource not found")
        fake.add("00000000000000aa", status="complete", path=os.path.join(self.dir, "done.iso"))
        w = tb.Watch()
        w.command("dir " + self.dir)
        snap = w.poll()
        self.assertTrue(snap["running"])
        self.assertEqual(snap["version"], "1.37.0")
        self.assertEqual(snap["speed"], 50)
        rows = {d["gid"]: d for d in snap["downloads"]}
        self.assertEqual(set(rows), {GID, GID2})
        d = rows[GID]
        self.assertEqual((d["name"], d["host"], d["status"], d["total"], d["done"], d["conns"], d["level"]),
                         ("game.rar", "files.example.net", "active", 1000, 250, 12, 8))
        self.assertEqual(rows[GID2]["error"], "Resource not found")
        dumped = json.dumps(snap)
        for leak in ("SECRETTOKEN123", "sid=abc", self.dir + "/game.rar", fake.secret):
            self.assertNotIn(leak, dumped)
        # aria2's default folder and User-Agent follow ours.
        self.assertEqual(fake.globals["dir"], self.dir)
        self.assertIn("Firefox/158.0", fake.globals["user-agent"])

    def test_the_user_agent_is_set_in_the_first_minute_after_boot(self):
        # time.monotonic() counts from boot, so it is under 60 on a machine
        # (or a CI runner) that has only just started.
        fake = self.running()
        real, started = tb.time.monotonic, tb.time.monotonic()
        tb.time.monotonic = lambda: real() - started + 5.0
        try:
            w = tb.Watch()
            w.command("dir " + self.dir)
            w.poll()
        finally:
            tb.time.monotonic = real
        self.assertIn("Firefox/158.0", fake.globals["user-agent"])

    def test_the_file_is_tagged_with_where_it_came_from(self):
        fake = self.running()
        part = self.put("game.rar")
        try:
            os.setxattr(part, "user.probe", b"1")
        except OSError:
            self.skipTest("no user xattrs here")
        fake.add(GID, path=part, options={"header": ["Referer: https://site.example/page", "Cookie: a=b;"]})
        w = tb.Watch()
        w.poll()
        self.assertEqual(os.getxattr(part, "user.xdg.origin.url"), SECRET_URL.encode())
        self.assertEqual(os.getxattr(part, "user.xdg.referrer.url"), b"https://site.example/page")

    def test_new_failures_are_announced_once(self):
        fake = self.running()
        fake.add(GID2, status="error", error="old failure")
        w = tb.Watch()
        self.assertEqual(w.poll()["events"], [])
        fake.add(GID, status="active")
        snap = w.poll()
        self.assertEqual(snap["events"], [])
        self.assertTrue(snap["addonSeen"])
        fake.downloads[GID]["status"] = "error"
        fake.downloads[GID]["errorMessage"] = "Connection reset"
        self.assertEqual(w.poll()["events"], [{"kind": "error", "name": "game.rar", "message": "Connection reset"}])
        self.assertEqual(w.poll()["events"], [])
        self.assertTrue(json.loads(pathlib.Path(tb.flags_path()).read_text())["addonSeen"])

    def chrome(self, version, browser="google-chrome"):
        folder = os.path.join(self.env["XDG_CONFIG_HOME"], browser)
        os.makedirs(folder, exist_ok=True)
        pathlib.Path(folder, "Last Version").write_text(version)

    def test_a_new_chrome_download_gets_the_current_version(self):
        self.chrome("160.0.8200.10")
        fake = self.running()
        old = {"user-agent": tb.CHROME_UA % 159}
        fake.add(GID2, options=old)
        w = tb.Watch()
        w.poll()
        fake.add(GID, options=old)
        w.poll()
        self.assertEqual(fake.downloads[GID]["options"]["user-agent"], tb.CHROME_UA % 160)
        # One that was running before the watcher started is not disturbed.
        self.assertEqual(fake.downloads[GID2]["options"]["user-agent"], tb.CHROME_UA % 159)
        changes = [c for c in fake.calls if c[0] == "changeOption"]
        w.poll()
        self.assertEqual([c for c in fake.calls if c[0] == "changeOption"], changes)

    def test_a_chrome_download_refused_under_the_old_version_is_started_again_once(self):
        self.chrome("160.0.8200.10")
        fake = self.running()
        w = tb.Watch()
        w.poll()
        fake.add(GID, status="error", error="status=403", options={"user-agent": tb.CHROME_UA % 159, "header": "Cookie: a=b;"})
        shot = w.poll()
        self.assertEqual((shot["events"], shot["downloads"]), ([], []))
        self.assertEqual(fake.added, 1)
        (gid, again), = fake.downloads.items()
        self.assertEqual(again["options"]["user-agent"], tb.CHROME_UA % 160)
        self.assertEqual(again["options"]["header"], "Cookie: a=b;")
        again.update(status="error", errorCode="22", errorMessage="status=403")
        shot = w.poll()
        self.assertEqual([e["message"] for e in shot["events"]], ["status=403"])
        w.poll()
        self.assertEqual(fake.added, 1)

    def test_other_failures_are_not_started_again(self):
        self.chrome("160.0.8200.10")
        fake = self.running()
        w = tb.Watch()
        w.poll()
        fake.add(GID, status="error", error="disk full", options={"user-agent": tb.CHROME_UA % 159})["errorCode"] = "9"
        self.assertEqual([e["message"] for e in w.poll()["events"]], ["disk full"])
        self.assertEqual(fake.added, 0)

    def test_only_a_stale_chrome_version_is_replaced(self):
        self.assertEqual(tb.current_chrome_ua(tb.CHROME_UA % 159), "")     # no Chrome here
        self.chrome("not a version")
        self.assertEqual(tb.current_chrome_ua(tb.CHROME_UA % 159), "")
        self.chrome("158.0.1.2", "chromium")
        self.assertEqual(tb.current_chrome_ua(tb.CHROME_UA % 159), tb.CHROME_UA % 158)
        self.chrome("160.0.1.2\n")
        self.assertEqual(tb.current_chrome_ua(tb.CHROME_UA % 159), tb.CHROME_UA % 160)
        for ua in (tb.CHROME_UA % 160, tb.CHROME_UA % 158, tb.CHROME_UA % 159 + " Edg/159.0.0.0", tb.firefox_ua(), "", None):
            self.assertEqual(tb.current_chrome_ua(ua), "", ua)

    def test_status_only_looks(self):
        fake = self.running()
        fake.add(GID)
        result = tb.cmd_status([])
        self.assertTrue(result["ok"])
        self.assertEqual(len(result["downloads"]), 1)
        self.assertNotIn("changeGlobalOption", [c[0] for c in fake.calls])
        self.assertNotIn("changeOption", [c[0] for c in fake.calls])

    def test_the_tuner_changes_connections_through_aria2(self):
        fake = self.running()
        fake.add(GID, total=40 << 30)
        w = tb.Watch()
        w.tuner.hosts["files.example.net"] = {"conns": 16, "rate": 1, "at": 1, "n": 1}
        w.poll()
        self.assertEqual(fake.downloads[GID]["options"]["split"], "16")
        self.assertEqual(fake.downloads[GID]["options"]["max-connection-per-server"], "16")
        self.assertEqual(w.meta[GID]["level"], 16)
        saved = json.loads(pathlib.Path(tb.tracks_path()).read_text())["tracks"]
        self.assertEqual(saved[GID]["host"], "files.example.net")
        self.assertEqual(saved[GID]["start"], 16)
        self.assertEqual(stat.S_IMODE(os.stat(tb.tracks_path()).st_mode), 0o600)

    def test_pause_resume_clear(self):
        fake = self.running()
        fake.add(GID)
        fake.add(GID2, status="error", error="x")
        w = tb.Watch()
        w.command("pause " + GID)
        self.assertEqual(fake.downloads[GID]["status"], "paused")
        w.command("resume " + GID)
        self.assertEqual(fake.downloads[GID]["status"], "waiting")
        w.command("clear " + GID2)
        self.assertNotIn(GID2, fake.downloads)
        w.command("pause nonsense")
        w.command("pause " + GID + " extra")
        self.assertEqual(fake.downloads[GID]["status"], "waiting")

    def test_cancel_deletes_only_an_unfinished_aria2_file_in_the_folder(self):
        fake = self.running()
        part = self.put("game.rar", b"x" * 100)
        control = self.put("game.rar.aria2")
        fake.add(GID, path=part)
        w = tb.Watch()
        w.command("dir " + self.dir)
        w.command("cancel " + GID)
        self.assertNotIn(GID, fake.downloads)
        self.assertFalse(os.path.exists(part))
        self.assertFalse(os.path.exists(control))
        self.assertEqual(w.notice, "Cancelled, and its unfinished file deleted")

    def test_cancel_keeps_a_file_without_its_control_file(self):
        fake = self.running()
        mine = self.put("mine.iso")
        fake.add(GID, path=mine)
        w = tb.Watch()
        w.command("dir " + self.dir)
        w.command("cancel " + GID)
        self.assertTrue(os.path.exists(mine))
        self.assertEqual(w.notice, "Cancelled")

    def test_cancel_never_deletes_outside_the_folder(self):
        fake = self.running()
        outside = os.path.join(self.tmp, "elsewhere.bin")
        for p in (outside, outside + ".aria2"):
            pathlib.Path(p).write_bytes(b"x")
        fake.add(GID, path=outside)
        w = tb.Watch()
        w.command("dir " + self.dir)
        w.command("cancel " + GID)
        self.assertTrue(os.path.exists(outside))
        self.assertFalse(tb.remove_partial(os.path.join(self.dir, "..", "elsewhere.bin"), self.dir))

    def test_cancel_refuses_a_finished_one(self):
        fake = self.running()
        done = self.put("done.iso")
        self.put("done.iso.aria2")
        fake.add(GID, status="complete", path=done)
        w = tb.Watch()
        w.command("dir " + self.dir)
        w.command("cancel " + GID)
        self.assertTrue(os.path.exists(done))
        self.assertEqual(w.notice, "It already finished")

    def test_cancel_keeps_file_when_removal_is_not_confirmed(self):
        fake = self.running()
        part = self.put("stuck.iso", b"partial")
        control = self.put("stuck.iso.aria2")
        fake.add(GID, status="active", path=part)
        orig_handle = fake.handle

        def stuck_handle(method, params):
            if method == "aria2.forceRemove":
                # Simulate aria2 not transitioning to removed in time
                return params[1]
            return orig_handle(method, params)

        fake.handle = stuck_handle
        orig_wait, orig_poll = tb.CANCEL_WAIT_S, tb.CANCEL_POLL_S
        tb.CANCEL_WAIT_S, tb.CANCEL_POLL_S = 0.05, 0.01
        try:
            w = tb.Watch()
            w.command("dir " + self.dir)
            w.command("cancel " + GID)
        finally:
            tb.CANCEL_WAIT_S, tb.CANCEL_POLL_S = orig_wait, orig_poll
        self.assertTrue(os.path.exists(part))
        self.assertTrue(os.path.exists(control))
        self.assertEqual(w.notice, "Could not confirm cancellation; file kept")

    def test_cancel_keeps_file_when_download_finishes_during_cancel(self):
        fake = self.running()
        part = self.put("raced.iso", b"complete-data")
        control = self.put("raced.iso.aria2")
        fake.add(GID, status="active", path=part)
        orig_handle = fake.handle

        def finish_on_remove(method, params):
            if method == "aria2.forceRemove":
                fake.downloads[params[1]]["status"] = "complete"
                return params[1]
            return orig_handle(method, params)

        fake.handle = finish_on_remove
        w = tb.Watch()
        w.command("dir " + self.dir)
        w.command("cancel " + GID)
        self.assertTrue(os.path.exists(part))
        self.assertTrue(os.path.exists(control))
        self.assertEqual(w.notice, "It already finished")

    def test_cancel_keeps_file_when_remove_result_fails(self):
        fake = self.running()
        part = self.put("busy.iso", b"partial")
        control = self.put("busy.iso.aria2")
        fake.add(GID, status="active", path=part)
        orig_handle = fake.handle

        def fail_remove_result(method, params):
            if method == "aria2.removeDownloadResult":
                raise Fault("Could not remove download result")
            return orig_handle(method, params)

        fake.handle = fail_remove_result
        w = tb.Watch()
        w.command("dir " + self.dir)
        w.command("cancel " + GID)
        self.assertTrue(os.path.exists(part))
        self.assertTrue(os.path.exists(control))
        self.assertEqual(w.notice, "Could not confirm cancellation; file kept")

    def test_cancel_keeps_replacement_file_with_different_inode(self):
        # Case 1: replaced between poll() and cancel()
        fake = self.running()
        part = self.put("swap1.iso", b"unfinished")
        control = self.put("swap1.iso.aria2")
        fake.add(GID, status="active", path=part)
        w = tb.Watch()
        w.command("dir " + self.dir)
        w.poll()
        # Replace swap1.iso with a brand new file (different inode)
        tmp_rep = self.put("swap1.iso.new", b"important-replacement")
        os.replace(tmp_rep, part)
        w.command("cancel " + GID)
        self.assertTrue(os.path.exists(part))
        self.assertEqual(pathlib.Path(part).read_bytes(), b"important-replacement")
        self.assertTrue(os.path.exists(control))
        self.assertEqual(w.notice, "Cancelled")

        # Case 2: replaced mid-cancel during forceRemove
        part2 = self.put("swap2.iso", b"unfinished")
        control2 = self.put("swap2.iso.aria2")
        fake.add(GID2, status="active", path=part2)
        orig_handle = fake.handle

        def swap_during_remove(method, params):
            res = orig_handle(method, params)
            if method == "aria2.forceRemove":
                rep2 = self.put("swap2.iso.new", b"completed-replacement")
                os.replace(rep2, part2)
            return res

        fake.handle = swap_during_remove
        w.command("cancel " + GID2)
        self.assertTrue(os.path.exists(part2))
        self.assertEqual(pathlib.Path(part2).read_bytes(), b"completed-replacement")
        self.assertTrue(os.path.exists(control2))
        self.assertEqual(w.notice, "Cancelled")

    def test_cancel_keeps_file_when_control_file_inode_changes(self):
        fake = self.running()
        part = self.put("ctrl.iso", b"data")
        control = self.put("ctrl.iso.aria2", b"v1")
        fake.add(GID, status="active", path=part)
        orig_handle = fake.handle

        def swap_control(method, params):
            res = orig_handle(method, params)
            if method == "aria2.forceRemove":
                rep = self.put("ctrl.iso.aria2.new", b"v2")
                os.replace(rep, control)
            return res

        fake.handle = swap_control
        w = tb.Watch()
        w.command("dir " + self.dir)
        w.command("cancel " + GID)
        self.assertTrue(os.path.exists(part))
        self.assertTrue(os.path.exists(control))
        self.assertEqual(w.notice, "Cancelled")

    def test_cancel_never_follows_symlink_inside_folder(self):
        fake = self.running()
        victim = self.put("victim.iso", b"precious")
        link = os.path.join(self.dir, "link.iso")
        os.symlink(victim, link)
        self.put("link.iso.aria2", b"x")
        fake.add(GID, status="active", path=link)
        w = tb.Watch()
        w.command("dir " + self.dir)
        w.command("cancel " + GID)
        self.assertTrue(os.path.exists(victim))
        self.assertEqual(pathlib.Path(victim).read_bytes(), b"precious")
        self.assertTrue(os.path.lexists(link))

    def test_cancel_does_not_delete_file_created_after_snapshot(self):
        fake = self.running()
        target = os.path.join(self.dir, "late.iso")
        control = self.put("late.iso.aria2", b"x")
        fake.add(GID, status="active", path=target)
        orig_handle = fake.handle

        def create_late_file(method, params):
            res = orig_handle(method, params)
            if method == "aria2.forceRemove":
                pathlib.Path(target).write_bytes(b"brand-new-file")
            return res

        fake.handle = create_late_file
        w = tb.Watch()
        w.command("dir " + self.dir)
        w.command("cancel " + GID)
        self.assertTrue(os.path.exists(target))
        self.assertEqual(pathlib.Path(target).read_bytes(), b"brand-new-file")
        self.assertFalse(os.path.exists(control))

    def test_retry_starts_again_with_the_same_headers(self):
        fake = self.running()
        fake.add(GID, status="error", error="Connection reset",
                 options={"header": "Referer: https://site.example/page\nCookie: sid=abc;", "out": "game.rar"})
        w = tb.Watch()
        w.command("retry " + GID)
        self.assertEqual(w.notice, "Started again where it stopped")
        self.assertNotIn(GID, fake.downloads)
        method, args = [c for c in fake.calls if c[0] == "addUri"][0]
        self.assertEqual(args[0], [SECRET_URL])
        self.assertEqual(args[1]["header"], ["Referer: https://site.example/page", "Cookie: sid=abc;"])
        self.assertEqual(args[1]["out"], "game.rar")

    def test_a_failure_after_many_finished_downloads_is_still_seen(self):
        fake = self.running()
        w = tb.Watch()
        w.folder = self.dir
        for i in range(60):
            fake.add("%016x" % (i + 1), status="complete")
        w.poll()
        fake.add(GID, status="error", error="Not Found")
        shot = w.poll()
        self.assertEqual([d["gid"] for d in shot["downloads"]], [GID])
        self.assertEqual([e["message"] for e in shot["events"]], ["Not Found"])

    def test_retry_resumes_into_the_same_unfinished_file(self):
        fake = self.running()
        w = tb.Watch()
        w.folder = self.dir
        path = os.path.join(self.dir, "game.1.rar")
        for p in (path, path + ".aria2"):
            with open(p, "wb") as fh:
                fh.write(b"x")
        fake.add(GID, status="error", path=path)
        w.command("retry " + GID)
        new = [d for g, d in fake.downloads.items() if g != GID]
        self.assertEqual(new[0]["options"]["out"], "game.1.rar")
        self.assertEqual(new[0]["options"]["dir"], self.dir)

    def test_retry_refuses_a_running_one(self):
        fake = self.running()
        fake.add(GID)
        w = tb.Watch()
        w.command("retry " + GID)
        self.assertEqual(w.notice, "Only a failed download can be retried")
        self.assertEqual(fake.added, 0)

    def test_dir_must_be_a_folder(self):
        w = tb.Watch()
        w.command("dir relative/path")
        w.command("dir " + os.path.join(self.tmp, "missing"))
        self.assertEqual(w.folder, "")
        spaced = os.path.join(self.tmp, "My Downloads")
        os.mkdir(spaced)
        w.command("dir " + spaced)
        self.assertEqual(w.folder, spaced)


class Process(Base):
    def run_watch(self, lines):
        """Sends the lines, waits for the first answer, then closes stdin."""
        with subprocess.Popen(["/usr/bin/python3", "-I", "-S", str(BRIDGE), "watch"], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=dict(os.environ)) as proc:
            proc.stdin.write("".join(line + "\n" for line in lines).encode())
            proc.stdin.flush()
            ready, _, _ = select.select([proc.stdout], [], [], 15)
            first = proc.stdout.readline() if ready else b""
            proc.stdin.close()
            rest = proc.stdout.read()
            err = proc.stderr.read()
            proc.wait(timeout=15)
            self.assertEqual(proc.returncode, 0, err.decode())
            return [json.loads(line) for line in (first + rest).decode().splitlines() if line.strip()]

    def test_watch_answers_and_exits_when_stdin_closes(self):
        fake = self.running()
        fake.add(GID, total=1000, done=10)
        shots = self.run_watch(["dir " + self.dir])
        self.assertGreaterEqual(len(shots), 1)
        self.assertEqual(shots[-1]["type"], "turbo")
        self.assertTrue(shots[-1]["running"])
        self.assertEqual(shots[-1]["downloads"][0]["gid"], GID)
        self.assertFalse(any(p.name == "__pycache__" for p in ROOT.rglob("*")))

    def test_usage(self):
        proc = subprocess.run(["/usr/bin/python3", "-I", "-S", str(BRIDGE), "frobnicate"], capture_output=True)
        self.assertEqual(proc.returncode, 2)
        self.assertFalse(json.loads(proc.stdout)["ok"])


if __name__ == "__main__":
    unittest.main()
