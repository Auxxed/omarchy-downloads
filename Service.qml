import QtQuick
import Quickshell.Io
import "Downloads.js" as D

// One per shell, shared by the bar widget on every monitor. It keeps one
// watcher running (bridge/downloads.py watch), which stats the download
// folder once a second and prints a JSON line only when the listing
// changes, each entry with its safety verdict. Detail checks, moves and
// trashing run as separate one-shot processes, one at a time.
//
// The watcher dies with a plugin reload; the new Service starts a fresh one,
// and everything it needs to pick up where it left off (when the panel was
// last opened, what was already announced, the verdict cache) lives in
// ~/.local/state/auxxed.downloads and ~/.cache/auxxed.downloads.
Item {
  id: root

  property var shell: null
  property var manifest: null

  // The bar widget that answers IPC, sends notifications and hands over
  // the settings below.
  property var owner: null
  property string folderSetting: ""
  property int oldDays: 30
  property bool configured: false

  readonly property string bridgePath: {
    var url = String(Qt.resolvedUrl("bridge/downloads.py"))
    return url.indexOf("file://") === 0 ? url.slice(7) : url
  }

  function bridge(args) {
    return ["/usr/bin/python3", "-I", "-S", root.bridgePath,
            "--dir", root.folderSetting, "--old-days", String(root.oldDays)].concat(args)
  }

  // ---------------------------------------------------------------- state

  property bool ready: false
  property var scan: D.emptyScan()
  property bool watching: false
  // Epoch ms of the last panel open, from the watcher (it keeps it on disk).
  property double seenAt: 0
  // Ticks while the panel is open so ages stay true; otherwise once a minute.
  property double now: Date.now()

  property bool busy: false
  property string action: ""
  property string actionTarget: ""
  property string lastError: ""
  property string notice: ""

  signal arrived(var rows)
  signal finished(bool ok, string what, string message)
  signal checked(string path, var result)
  signal openVerified(bool ok, string action, string path, string error, bool changed, bool blocked)

  readonly property int maxLine: 4 * 1024 * 1024

  function parse(text) {
    var trimmed = String(text || "").replace(/^\s+|\s+$/g, "")
    if (trimmed === "" || trimmed.length > maxLine) return null
    try {
      var msg = JSON.parse(trimmed)
      return msg && typeof msg === "object" && !(msg instanceof Array) ? msg : null
    } catch (e) {
      return null
    }
  }

  // --------------------------------------------------------------- watcher

  property bool stopping: false
  property int failures: 0
  property double startedAt: 0

  function applyScan(msg) {
    var s = D.cleanScan(msg)
    if (s.seenAt > 0) root.seenAt = s.seenAt
    scan = s
    ready = true
    if (s.arrived.length > 0) arrived(s.arrived)
  }

  function send(line) {
    if (watcher.running) watcher.write(line + "\n")
  }

  function rescan() { send("rescan") }

  function markSeen() {
    var ms = Math.floor(Date.now())
    root.seenAt = ms
    // A fresh copy so the bar's count drops at once.
    var s = Object.assign({}, scan)
    s.seenAt = ms
    scan = s
    send("seen " + ms)
  }

  function restartWatcher() {
    if (stopping || !configured) return
    if (watcher.running) {
      root.restartPending = true
      watcher.signal(15)
    } else {
      respawn.stop()
      watcher.running = true
    }
  }
  property bool restartPending: false

  Process {
    id: watcher
    command: root.bridge(["watch"])
    stdinEnabled: true
    stdout: SplitParser {
      splitMarker: "\n"
      onRead: function(line) {
        if (!root || root.stopping || line.length > root.maxLine) return
        var msg = root.parse(line)
        if (msg) root.applyScan(msg)
      }
    }
    onStarted: if (root) root.startedAt = Date.now()
    onExited: function(exitCode) {
      if (!root || root.stopping) return
      if (root.restartPending) {
        root.restartPending = false
        root.failures = 0
        watcher.running = true
        return
      }
      // A watcher that ran for a healthy minute starts the count again.
      if (Date.now() - root.startedAt > 60000) root.failures = 0
      root.failures++
      // Said once per streak: the panel shows it until the watcher is back.
      if (root.failures === 3) root.applyScan({ type: "scan", ok: false, error: "The folder watcher keeps stopping; retrying", seenAt: root.seenAt })
      respawn.interval = D.backoff(root.failures)
      respawn.restart()
    }
  }

  Timer {
    id: respawn
    repeat: false
    onTriggered: if (root && !root.stopping && root.configured && !watcher.running) watcher.running = true
  }

  // Settings arrive from the leader; the first push starts the watcher.
  onFolderSettingChanged: restartWatcher()
  onOldDaysChanged: restartWatcher()
  onConfiguredChanged: if (configured) {
    restartWatcher()
    startTurboWatcher()
  }

  Timer {
    id: clockTimer
    interval: root.watching ? 15000 : 60000
    running: true
    repeat: true
    onTriggered: if (root) root.now = Date.now()
  }

  onWatchingChanged: {
    root.now = Date.now()
    if (watching) rescan()
  }

  // ---------------------------------------------------------------- checks
  //
  // The full verdict with matched lines, for the safety sheet and for IPC
  // `check`. One at a time; a request while one runs replaces the queued one.

  property var checks: ({})
  property var checkOrder: []
  property string checkBuf: ""
  property string checkPath: ""
  property string checkQueued: ""

  function requestCheck(path) {
    var p = D.cleanCheckArg(path)
    if (p === "") return false
    if (checkProc.running) {
      if (p !== checkPath) checkQueued = p
      return true
    }
    checkPath = p
    checkBuf = ""
    checkProc.command = bridge(["check", p])
    checkProc.running = true
    return true
  }

  function storeCheck(path, result) {
    var map = checks
    var order = checkOrder.filter(function(k) { return k !== path })
    order.push(path)
    map[path] = { at: Date.now(), result: result }
    while (order.length > 40) delete map[order.shift()]
    checkOrder = order
    checks = map
    checksChanged()
  }

  function cachedCheck(path, maxAgeMs) {
    var hit = checks[path]
    return hit && Date.now() - hit.at <= maxAgeMs ? hit.result : null
  }

  Process {
    id: checkProc
    stdout: SplitParser {
      splitMarker: ""
      onRead: function(chunk) {
        if (!root) return
        if (root.checkBuf.length + chunk.length <= 1024 * 1024) root.checkBuf += chunk
        else checkProc.signal(15)
      }
    }
    onExited: function(exitCode) {
      if (!root) return
      var result = D.cleanCheck(root.parse(root.checkBuf))
      var path = root.checkPath
      root.checkBuf = ""
      root.checkPath = ""
      if (root.stopping) return
      root.storeCheck(path, result)
      root.checked(path, result)
      if (root.checkQueued !== "") {
        var next = root.checkQueued
        root.checkQueued = ""
        root.requestCheck(next)
      }
    }
  }

  // A check stuck on a slow disk is stopped after 20 s.
  Timer {
    id: checkDeadline
    interval: 20000
    running: checkProc.running
    onTriggered: if (checkProc && checkProc.running) checkProc.signal(15)
  }

  // --------------------------------------------------------------- actions

  property string actionBuf: ""

  // Only paths the watcher listed are acted on.
  function listed(path) {
    var files = scan.files
    for (var i = 0; i < files.length; i++) if (files[i].path === path) return files[i]
    return null
  }

  function start(kind, command, target) {
    if (busy) {
      lastError = "Busy with the last request"
      return false
    }
    busy = true
    action = kind
    actionTarget = target
    lastError = ""
    notice = ""
    actionBuf = ""
    actionProc.command = command
    actionProc.running = true
    return true
  }

  function moveFile(path, dest) {
    var f = listed(path)
    if (!f || !/^(~|\/)/.test(String(dest)) || /[\n\r\u0000]/.test(String(dest))) return false
    return start("move", bridge(["move", f.path, String(dest)]), f.path)
  }

  // gio trash moves it to the desktop's Trash, where it can be restored.
  function trashFile(path) {
    var f = listed(path)
    if (!f) return false
    return start("trash", ["/usr/bin/gio", "trash", "--", f.path], f.path)
  }

  // Re-verify identity and re-classify a file through the bridge right before
  // opening it, so a replacement can never open under a stale verdict.
  property bool openBusy: false
  property string openBuf: ""
  property var openRequest: null

  function requestOpen(f) {
    if (!f || typeof f.path !== "string" || openProc.running) return false
    var cur = listed(f.path)
    if (!cur || !D.validStamp(f.stamp) || cur.stamp !== f.stamp) return false
    var how = D.openAction(cur)
    if (how !== "open" && how !== "folder" && how !== "text") return false
    openBusy = true
    openBuf = ""
    openRequest = { path: cur.path, stamp: cur.stamp, action: how }
    openProc.command = bridge(["verify", cur.path, cur.stamp, how])
    openProc.running = true
    return true
  }

  Process {
    id: openProc
    stdout: SplitParser {
      splitMarker: ""
      onRead: function(chunk) {
        if (!root) return
        if (root.openBuf.length + chunk.length <= 65536) root.openBuf += chunk
        else openProc.signal(15)
      }
    }
    onExited: function(exitCode) {
      if (!root) return
      var req = root.openRequest
      var res = D.cleanOpenVerify(root.parse(root.openBuf))
      root.openBuf = ""
      root.openRequest = null
      root.openBusy = false
      if (root.stopping || !req) return
      var cur = root.listed(req.path)
      var sameListing = !!cur && cur.stamp === req.stamp
      var confirmed = exitCode === 0 && res.ok && sameListing
        && res.path === req.path && res.stamp === req.stamp && res.action === req.action
      if (!confirmed) {
        root.rescan()
        var changed = res.changed || !sameListing
        var err = !sameListing && res.ok ? "Not opened: the file changed since it was listed" : res.error
        root.openVerified(false, "", req.path, err, changed, res.blocked)
        return
      }
      root.openVerified(true, res.action, res.path, "", false, false)
    }
  }

  Timer {
    id: openDeadline
    interval: 15000
    running: openProc.running
    onTriggered: if (openProc && openProc.running) openProc.signal(15)
  }

  Process {
    id: actionProc
    stdout: SplitParser {
      splitMarker: ""
      onRead: function(chunk) {
        if (root && root.actionBuf.length + chunk.length <= 65536) root.actionBuf += chunk
      }
    }
    onExited: function(exitCode) {
      if (!root) return
      var kind = root.action
      var ok, text
      if (kind === "trash") {
        ok = exitCode === 0
        text = ok ? "Moved to the Trash" : "Could not move it to the Trash"
      } else {
        var msg = root.parse(root.actionBuf)
        ok = !!msg && msg.ok === true
        text = msg ? D.plain(ok ? msg.message : msg.error, 300) : "The bridge stopped unexpectedly"
      }
      root.actionBuf = ""
      root.busy = false
      root.action = ""
      root.actionTarget = ""
      if (root.stopping) return
      if (ok) root.notice = text
      else root.lastError = text
      root.finished(ok, kind, text)
      root.rescan()
    }
  }

  Timer {
    id: actionDeadline
    interval: 120000
    running: actionProc.running
    onTriggered: if (actionProc && actionProc.running) actionProc.signal(15)
  }

  Timer {
    id: noticeTimer
    interval: 5000
    running: root.notice !== ""
    onTriggered: if (root) root.notice = ""
  }

  // ----------------------------------------------------------------- turbo
  //
  // Big downloads over many connections, through aria2. A second watcher
  // (bridge/turbo.py watch) asks aria2 on 127.0.0.1 every second or so,
  // tunes what runs and prints a JSON line whenever anything changes. It
  // is told the download folder, and the panel's pause, resume, cancel and
  // retry, on stdin.

  property bool turboOn: true
  property var turbo: D.emptyTurbo()
  property string turboDir: ""
  property int turboFailures: 0
  property double turboStartedAt: 0

  signal turboFailed(var event)

  readonly property string turboPath: {
    var url = String(Qt.resolvedUrl("bridge/turbo.py"))
    return url.indexOf("file://") === 0 ? url.slice(7) : url
  }

  function turboBridge(args) {
    return ["/usr/bin/python3", "-I", "-S", root.turboPath].concat(args)
  }

  function applyTurbo(msg) {
    var t = D.cleanTurbo(msg)
    turbo = t
    if (t.notice !== "") root.notice = t.notice
    for (var i = 0; i < t.events.length; i++) turboFailed(t.events[i])
  }

  // aria2's default folder follows the one this panel lists.
  function syncTurboDir() {
    var d = scan.ok ? scan.dir : ""
    if (d === "" || d === turboDir || !turboWatcher.running) return
    turboDir = d
    turboWatcher.write("dir " + d + "\n")
  }

  function turboCommand(verb, gid) {
    var v = D.cleanVerb(verb)
    if (v === "" || !D.GID.test(String(gid)) || !turboWatcher.running) return false
    turboWatcher.write(v + " " + gid + "\n")
    return true
  }

  function startTurboWatcher() {
    if (stopping || !configured || !turboOn || turboWatcher.running) return
    turboRespawn.stop()
    turboWatcher.running = true
  }

  onScanChanged: syncTurboDir()
  onTurboOnChanged: {
    if (turboOn) {
      startTurboWatcher()
      return
    }
    turboRespawn.stop()
    if (turboWatcher.running) turboWatcher.signal(15)
    turbo = D.emptyTurbo()
  }

  Process {
    id: turboWatcher
    command: root.turboBridge(["watch"])
    stdinEnabled: true
    stdout: SplitParser {
      splitMarker: "\n"
      onRead: function(line) {
        if (!root || root.stopping || line.length > root.maxLine) return
        var msg = root.parse(line)
        if (msg) root.applyTurbo(msg)
      }
    }
    onStarted: {
      if (!root) return
      root.turboStartedAt = Date.now()
      root.turboDir = ""
      root.syncTurboDir()
    }
    onExited: function(exitCode) {
      if (!root || root.stopping || !root.turboOn || !root.configured) return
      if (Date.now() - root.turboStartedAt > 60000) root.turboFailures = 0
      root.turboFailures++
      turboRespawn.interval = D.backoff(root.turboFailures)
      turboRespawn.restart()
    }
  }

  Timer {
    id: turboRespawn
    repeat: false
    onTriggered: if (root) root.startTurboWatcher()
  }

  // Setting up and starting aria2: one step at a time, stopping at the
  // first that fails. The bridge answers JSON; systemctl its exit code.

  property bool turboBusy: false
  property var turboSteps: []
  property string turboDone: ""
  property string turboStepOut: ""
  property string turboStepErr: ""

  function runTurbo(steps, doneText) {
    if (turboBusy) {
      lastError = "Busy with the last request"
      return false
    }
    turboBusy = true
    lastError = ""
    turboSteps = steps.slice(1)
    turboDone = doneText
    turboStepOut = ""
    turboStepErr = ""
    turboStep.command = steps[0]
    turboStep.running = true
    return true
  }

  function setupTurbo() {
    if (!scan.ok || scan.dir === "") {
      lastError = "The download folder could not be read"
      return false
    }
    return runTurbo([
      turboBridge(["setup", "--dir", scan.dir]),
      ["/usr/bin/systemctl", "--user", "daemon-reload"],
      ["/usr/bin/systemctl", "--user", "enable", "--now", D.TURBO_UNIT]
    ], "Turbo is on. Connect your browser next.")
  }

  function startTurbo() {
    return runTurbo([["/usr/bin/systemctl", "--user", "enable", "--now", D.TURBO_UNIT]], "aria2 started")
  }

  Process {
    id: turboStep
    stdout: SplitParser {
      splitMarker: ""
      onRead: function(chunk) { if (root && root.turboStepOut.length + chunk.length <= 65536) root.turboStepOut += chunk }
    }
    stderr: SplitParser {
      splitMarker: "\n"
      onRead: function(line) { if (root && root.turboStepErr === "") root.turboStepErr = D.plain(line, 200) }
    }
    onExited: function(exitCode) {
      if (!root) return
      var msg = root.parse(root.turboStepOut)
      var err = root.turboStepErr
      root.turboStepOut = ""
      root.turboStepErr = ""
      if (root.stopping) return
      if (exitCode !== 0 || (msg && msg.ok === false)) {
        root.turboBusy = false
        root.turboSteps = []
        root.lastError = msg && msg.error ? D.plain(msg.error, 200) : (err || "That did not work (exit " + exitCode + ")")
        return
      }
      if (root.turboSteps.length > 0) {
        turboStep.command = root.turboSteps[0]
        root.turboSteps = root.turboSteps.slice(1)
        turboStep.running = true
        return
      }
      root.turboBusy = false
      root.notice = root.turboDone
      root.startTurboWatcher()
      if (turboWatcher.running) turboWatcher.write("refresh\n")
    }
  }

  Timer {
    id: turboStepDeadline
    interval: 60000
    running: turboStep.running
    onTriggered: if (turboStep && turboStep.running) turboStep.signal(15)
  }

  // The RPC secret for the add-on: read by the bridge, handed to wl-copy
  // on stdin, never on a command line.

  property string secretBuf: ""
  property string pendingCopy: ""

  function copySecret() {
    if (secretProc.running || copyProc.running) return false
    secretBuf = ""
    secretProc.running = true
    return true
  }

  Process {
    id: secretProc
    command: root.turboBridge(["secret"])
    stdout: SplitParser {
      splitMarker: ""
      onRead: function(chunk) { if (root && root.secretBuf.length + chunk.length <= 4096) root.secretBuf += chunk }
    }
    onExited: function(exitCode) {
      if (!root) return
      var msg = root.parse(root.secretBuf)
      root.secretBuf = ""
      if (root.stopping) return
      if (!msg || msg.ok !== true || !/^[A-Za-z0-9_-]{24,128}$/.test(String(msg.secret))) {
        root.lastError = "Set up Turbo first"
        return
      }
      root.pendingCopy = String(msg.secret)
      copyProc.running = true
    }
  }

  Process {
    id: copyProc
    command: ["/usr/bin/wl-copy"]
    stdinEnabled: true
    onStarted: {
      if (!root) return
      write(root.pendingCopy)
      root.pendingCopy = ""
      stdinEnabled = false
    }
    onExited: function(exitCode) {
      stdinEnabled = true
      if (!root || root.stopping) return
      if (exitCode === 0) root.notice = "Secret copied. Paste it into the add-on's server settings."
      else root.lastError = "Could not copy the secret"
    }
  }

  Component.onDestruction: {
    stopping = true
    respawn.stop()
    clockTimer.stop()
    checkDeadline.stop()
    openDeadline.stop()
    actionDeadline.stop()
    noticeTimer.stop()
    turboRespawn.stop()
    turboStepDeadline.stop()
    if (watcher.running) watcher.signal(15)
    if (turboWatcher.running) turboWatcher.signal(15)
    if (checkProc.running) checkProc.signal(15)
    if (openProc.running) openProc.signal(15)
    if (secretProc.running) secretProc.signal(15)
    if (copyProc.running) copyProc.signal(15)
  }
}
