import QtQuick
import QtQuick.Controls
import Quickshell
import Quickshell.Io
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "Downloads.js" as D

// What landed in the download folder, newest first, each with a safety
// verdict worked out from its bytes before anything runs: Safe-looking,
// Look first or Danger, with the reasons and the script lines behind them.
// Left click opens the panel, right click opens the folder.
Panel {
  id: root
  moduleName: "auxxed.downloads"
  // One IPC handler for all bars, registered by the leader below.
  ipcTarget: ""
  manageIpc: false

  readonly property var service: (bar && bar.shell && typeof bar.shell.serviceFor === "function")
    ? bar.shell.serviceFor(moduleName) : null
  readonly property bool leader: service ? service.owner === root : false

  function claim() {
    if (service && !service.owner) service.owner = root
  }

  readonly property color fg: bar ? bar.foreground : Commons.Color.foreground
  readonly property color dim: Qt.darker(fg, 1.45)
  readonly property color faint: Qt.darker(fg, 2.2)
  readonly property color urgent: bar ? bar.urgent : Commons.Color.urgent
  readonly property string fontFamily: bar ? bar.fontFamily : Style.font.family

  function toneColor(tone) {
    if (tone === "urgent") return root.urgent
    if (tone === "accent") return Commons.Color.accent
    if (tone === "fg") return root.fg
    return root.dim
  }

  // -------------------------------------------------------------- settings

  readonly property bool notifyDone: setting("notify", true) !== false
  readonly property bool showCount: setting("showCount", true) !== false
  readonly property string folderSetting: {
    var v = String(setting("folder", "") || "").trim()
    return /^(~|\/)/.test(v) && !/[\n\r\u0000]/.test(v) && v.length <= 1000 ? v : ""
  }
  readonly property string moveTo: {
    var v = String(setting("moveTo", "~/Work") || "").trim()
    return /^(~|\/)/.test(v) && !/[\n\r\u0000]/.test(v) && v.length <= 1000 ? v : "~/Work"
  }
  readonly property int oldDays: {
    var d = Math.round(Number(setting("oldDays", 30)))
    return d >= 1 && d <= 3650 ? d : 30
  }
  readonly property string filter: D.cleanFilter(setting("filter", "all"))
  readonly property bool turboOn: setting("turbo", true) !== false

  function persist(values) {
    var entry = { id: moduleName }
    var src = settings || {}
    for (var key in src) if (key !== "id") entry[key] = src[key]
    for (var name in values) entry[name] = values[name]
    settings = entry
    if (bar && bar.shell && typeof bar.shell.updateEntryInline === "function")
      bar.shell.updateEntryInline(moduleName, entry)
  }

  // The service runs on the leader's copy of the settings.
  function pushSettings() {
    if (!leader || !service) return
    service.folderSetting = folderSetting
    service.oldDays = oldDays
    service.turboOn = turboOn
    service.configured = true
  }

  onLeaderChanged: pushSettings()
  onTurboOnChanged: pushSettings()
  onFolderSettingChanged: pushSettings()
  onOldDaysChanged: pushSettings()

  // ----------------------------------------------------------------- state

  readonly property var scan: service && service.scan ? service.scan : D.emptyScan()
  readonly property bool ready: service ? service.ready === true : false
  readonly property bool busy: service ? service.busy === true : false
  readonly property double now: service ? service.now : Date.now()
  // The panel's "New" means new since the open before this one: opening
  // marks everything seen, so the mark is taken first.
  property double openedSeenAt: 0
  readonly property double seenAt: opened ? openedSeenAt : scan.seenAt

  readonly property var look: D.barState(scan, now, showCount, turboOn ? turbo : null)
  readonly property string barText: look.glyph + (look.text !== "" && !(bar && bar.vertical) ? " " + look.text : "")
  readonly property string tooltip: ready ? D.tooltip(scan, now, turboOn ? turbo : null) : "Downloads"
  readonly property string statusLine: !ready ? "Starting" : D.statusLine(scan, now)

  readonly property var rows: D.filterRows(scan.files, filter, seenAt, now, oldDays)
  readonly property int dangerCount: D.countVerdict(scan.files, "danger")
  readonly property int lookCount: D.countVerdict(scan.files, "look")
  readonly property var newest: scan.files.length > 0 ? scan.files[0] : null

  // Turbo: big downloads through aria2, from the service's second watcher.
  readonly property var turbo: service && service.turbo ? service.turbo : D.emptyTurbo()
  readonly property string turboStage: D.turboStage(turbo)
  readonly property var turboRows: turboOn ? turbo.downloads : []
  readonly property var turboCard: D.turboCard(turbo)
  readonly property bool turboBusy: service ? service.turboBusy === true : false
  // The browser steps stay open until the add-on has sent something, unless
  // you fold them yourself.
  property var turboHelpChoice: null
  readonly property bool turboHelpOpen: turboHelpChoice === null ? !turbo.addonSeen : turboHelpChoice === true

  // Rows keyed by gid, so a download's row survives the watcher's updates
  // (one a second while it runs) and a click is never lost to a rebuild.
  ListModel { id: turboModel }

  function syncTurboModel() {
    var list = turboRows
    var same = list.length === turboModel.count
    for (var i = 0; same && i < list.length; i++) if (turboModel.get(i).gid !== list[i].gid) same = false
    if (same) return
    turboModel.clear()
    for (var j = 0; j < list.length; j++) turboModel.append({ gid: list[j].gid })
  }
  onTurboRowsChanged: syncTurboModel()

  function turboRow(gid) {
    for (var i = 0; i < turboRows.length; i++) if (turboRows[i].gid === gid) return turboRows[i]
    return null
  }

  // The row whose safety sheet is open, by path.
  property string expandedPath: ""
  readonly property var expandedFile: {
    for (var i = 0; i < rows.length; i++) if (rows[i].path === expandedPath) return rows[i]
    return null
  }
  // The full check for the open sheet, once it is in.
  readonly property var sheet: {
    if (!service || expandedPath === "") return null
    void service.checks
    return service.cachedCheck(expandedPath, 600000)
  }

  // ---------------------------------------------------------------- actions

  property string toast: ""
  function say(text) {
    toast = D.plain(text, 120)
    toastTimer.restart()
  }

  Timer {
    id: toastTimer
    interval: 2500
    onTriggered: if (root) root.toast = ""
  }

  function expand(f) {
    if (!f) return
    if (expandedPath === f.path) {
      expandedPath = ""
      return
    }
    expandedPath = f.path
    trashArmed = ""
    if (service && !service.cachedCheck(f.path, 30000)) service.requestCheck(f.path)
  }

  // Open only after the bridge re-verifies file identity and re-classifies
  // fresh from the open descriptor: scripts as text in less (no LESSOPEN
  // preprocessor), programs not at all.
  property string pendingOpenPath: ""

  function openFile(f) {
    if (!f) return
    var how = D.openAction(f)
    if (how === "open" || how === "folder" || how === "text") {
      if (!service) return
      pendingOpenPath = f.path
      if (!service.requestOpen(f)) {
        pendingOpenPath = ""
        say(service.openBusy ? "Still verifying the last file" : "Not opened: the file changed since it was listed")
        service.rescan()
      }
      return
    }
    if (expandedPath !== f.path) expand(f)
    say(f.verdict === "danger" ? "Not opened: it looks dangerous" : "Not opened: it would run as a program")
  }

  function revealFile(f) {
    var dir = scan.dir
    if (!f || dir.charAt(0) !== "/") return
    Quickshell.execDetached(["/usr/bin/xdg-open", dir])
    close()
  }

  function copyPath(f) {
    if (!f) return
    Quickshell.execDetached(["/usr/bin/wl-copy", "--", f.path])
    say("Path copied")
  }

  function copyFile(f) {
    if (!f) return
    Quickshell.execDetached(["/usr/bin/wl-copy", "--type", "text/uri-list", "--", D.fileUrl(f.path)])
    say("File copied: paste it into a file manager or chat")
  }

  function moveFile(f, dest) {
    if (!f || !service || busy) return
    if (service.moveFile(f.path, dest)) say("Moving to " + dest)
  }

  // Trash takes two presses within four seconds.
  property string trashArmed: ""
  Timer {
    id: trashTimer
    interval: 4000
    onTriggered: if (root) root.trashArmed = ""
  }

  function trashFile(f) {
    if (!f || !service || busy) return
    if (trashArmed !== f.path) {
      trashArmed = f.path
      trashTimer.restart()
      say("Press again to move it to the Trash")
      return
    }
    trashArmed = ""
    trashTimer.stop()
    service.trashFile(f.path)
  }

  property string turboArmed: ""
  Timer {
    id: turboArmTimer
    interval: 4000
    onTriggered: if (root) root.turboArmed = ""
  }

  function turboDo(verb, d) {
    if (!service || !d) return
    if (!service.turboCommand(verb, d.gid)) say("Turbo is not answering")
  }

  // Cancel deletes the unfinished file, so it takes two presses.
  function cancelTurbo(d) {
    if (!d) return
    if (turboArmed !== d.gid) {
      turboArmed = d.gid
      turboArmTimer.restart()
      return
    }
    turboArmed = ""
    turboDo("cancel", d)
  }

  function copyInstall() {
    Quickshell.execDetached(["/usr/bin/wl-copy", "--", D.INSTALL_COMMAND])
    say("Copied: " + D.INSTALL_COMMAND)
  }

  function openAddon() {
    Quickshell.execDetached(["/usr/bin/xdg-open", D.ADDON_URL])
  }

  function openChromeAddon() {
    Quickshell.execDetached(["/usr/bin/xdg-open", D.CHROME_ADDON_URL])
  }

  function copyChromeUa() {
    Quickshell.execDetached(["/usr/bin/wl-copy", "--", D.CHROME_UA_LINE])
    say("Copied Chrome's User-Agent")
  }

  function setFilter(value) {
    var f = D.cleanFilter(value)
    if (f !== filter) persist({ filter: f })
    cursorIndex = -1
  }

  function cycleFilter(step) {
    var at = 0
    for (var i = 0; i < D.FILTERS.length; i++) if (D.FILTERS[i].value === filter) at = i
    setFilter(D.FILTERS[(at + step + D.FILTERS.length) % D.FILTERS.length].value)
  }

  // --------------------------------------------------------------- keyboard

  property int cursorIndex: -1
  property bool keyboardNav: false
  property bool settingsOpen: false
  readonly property var cursorFile: cursorIndex >= 0 && cursorIndex < rows.length ? rows[cursorIndex]
    : (expandedFile ? expandedFile : null)

  function moveCursor(delta) {
    if (rows.length === 0) return
    keyboardNav = true
    if (cursorIndex < 0) cursorIndex = delta > 0 ? 0 : rows.length - 1
    else cursorIndex = Math.max(0, Math.min(rows.length - 1, cursorIndex + delta))
  }

  function scrollIntoView(item) {
    if (!panelFlick || !item) return
    Qt.callLater(function() {
      if (!root || !item || !panelFlick) return
      var margin = Style.space(8)
      var top = item.mapToItem(panelFlick.contentItem, 0, 0).y
      var bottom = top + item.height
      var maxY = Math.max(0, panelFlick.contentHeight - panelFlick.height)
      if (top < panelFlick.contentY + margin) panelFlick.contentY = Math.max(0, top - margin)
      else if (bottom > panelFlick.contentY + panelFlick.height - margin)
        panelFlick.contentY = Math.min(maxY, bottom + margin - panelFlick.height)
    })
  }

  // The file under the cursor, so it can be found again when the list moves.
  property string cursorPath: ""
  function noteCursor() { cursorPath = cursorIndex >= 0 && cursorIndex < rows.length ? rows[cursorIndex].path : "" }
  onCursorIndexChanged: noteCursor()
  onRowsChanged: {
    cursorIndex = D.keepCursor(rows, cursorPath, cursorIndex)
    noteCursor()
  }

  // A native drag is under way: the panel lets the rest of the screen take
  // the drop (see the mask on the panel below).
  property bool dragging: false

  // ------------------------------------------------------ shell plumbing

  // The shell's own summon/hide/toggle pick the focused monitor's copy.
  function viaShell(action) {
    var sh = bar ? bar.shell : null
    if (!sh || typeof sh[action] !== "function") return false
    if (action === "hide") sh.hide(moduleName)
    else sh[action](moduleName, "{}")
    return true
  }

  function sendNotice(n) {
    if (!n) return
    Quickshell.execDetached([
      "/usr/bin/omarchy-notification-send",
      "-g", n.glyph,
      "-u", n.urgency,
      n.headline,
      n.body,
      "--exec", "/usr/bin/omarchy-shell", "downloads", "open"
    ])
  }

  onServiceChanged: {
    claim()
    pushSettings()
  }
  onOpenedChanged: {
    if (service) service.watching = opened
    if (opened) {
      openedSeenAt = scan.seenAt
      if (service) service.markSeen()
      keyboardNav = false
      cursorIndex = -1
      trashArmed = ""
      turboArmed = ""
      pendingOpenPath = ""
      if (panelFlick) panelFlick.contentY = 0
      Qt.callLater(function() { if (root && root.opened && keyCatcher) keyCatcher.forceActiveFocus() })
    } else {
      dragging = false
      pendingOpenPath = ""
    }
  }
  Component.onCompleted: {
    claim()
    pushSettings()
  }
  Component.onDestruction: {
    toastTimer.stop()
    trashTimer.stop()
    turboArmTimer.stop()
    if (service) {
      if (opened) service.watching = false
      if (service.owner === root) service.owner = null
    }
  }

  Connections {
    target: root.service
    ignoreUnknownSignals: true
    // Deferred so a leader leaving during shell teardown never builds a new
    // IpcHandler mid-destruction.
    function onOwnerChanged() { Qt.callLater(function() { if (root) root.claim() }) }
    function onArrived(rows) {
      if (!root.leader || !root.notifyDone || !rows || rows.length === 0) return
      root.sendNotice(D.arrivalNotice(rows))
    }
    // The add-on already took it from the browser: a failure is said even with
    // finish notifications off.
    function onTurboFailed(e) {
      if (root.leader) root.sendNotice(D.turboNotice(e))
    }
    function onFinished(ok, what, message) {
      if (root.opened) root.say(message)
      if (ok && root.expandedPath !== "" && !root.service.listed(root.expandedPath)) root.expandedPath = ""
    }
    function onOpenVerified(ok, action, verifiedPath, error, changed, blocked) {
      if (root.pendingOpenPath === "" || root.pendingOpenPath !== verifiedPath) return
      root.pendingOpenPath = ""
      if (!ok) {
        if ((changed || blocked) && root.opened) {
          root.expandedPath = verifiedPath
          if (root.service) root.service.requestCheck(verifiedPath)
        }
        if (root.opened) root.say(error || "Not opened: file could not be verified")
        return
      }
      if (!root.opened) return
      if (action === "open" || action === "folder") {
        Quickshell.execDetached(["/usr/bin/xdg-open", verifiedPath])
        root.close()
      } else if (action === "text") {
        Quickshell.execDetached(["/usr/bin/omarchy-launch-tui", "/usr/bin/less", "-L", "--", verifiedPath])
        root.close()
      }
    }
  }

  Loader {
    active: root.leader
    sourceComponent: IpcHandler {
      target: "downloads"

      // The leader answers IPC, but the panel belongs on the monitor you're
      // looking at: the bar knows which copy that is.
      function open(): void { if (!root.viaShell("summon")) root.open() }
      function close(): void { if (!root.viaShell("hide")) root.close() }
      function toggle(): void { if (!root.viaShell("toggle")) root.toggle() }
      function status(): string {
        return JSON.stringify(D.statusJson(root.scan, Date.now(), root.scan.seenAt))
      }
      // Turbo's downloads and what the tuner is doing. Read only.
      function turbo(): string {
        return JSON.stringify(D.turboJson(root.service ? root.service.turbo : null))
      }
      // The verdict for one path in the download folder. The bridge
      // resolves symlinks and refuses anything outside the folder. A path
      // not checked lately answers "pending"; ask again a moment later.
      function check(path: string): string {
        var p = D.cleanCheckArg(path)
        if (p === "") return JSON.stringify({ ok: false, error: "Give an absolute path" })
        if (!root.service) return JSON.stringify({ ok: false, error: "Not ready" })
        var dir = root.scan.dir
        if (dir !== "" && p.indexOf(dir + "/") !== 0)
          return JSON.stringify({ ok: false, error: "Only files in " + root.scan.display + " are checked" })
        var hit = root.service.cachedCheck(p, 60000)
        if (hit) return JSON.stringify(hit)
        root.service.requestCheck(p)
        return JSON.stringify({ ok: false, pending: true, path: p, message: "Checking; ask again in a moment" })
      }
    }
  }

  // ------------------------------------------------------------- bar button

  implicitWidth: button.implicitWidth
  implicitHeight: button.implicitHeight

  WidgetButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    text: root.barText
    tooltipText: root.tooltip
    useActiveColor: true
    active: root.look.tone === "accent" || root.look.tone === "urgent"
    activeColor: root.look.tone === "urgent" ? root.urgent : Commons.Color.accent
    dimmed: root.look.tone === "dim"
    onPressed: function(b) {
      if (b === Qt.RightButton) {
        if (root.scan.dir.charAt(0) === "/") {
          Quickshell.execDetached(["/usr/bin/xdg-open", root.scan.dir])
          // Opening the folder is looking at the downloads: the count goes.
          if (root.service) root.service.markSeen()
        }
      } else root.toggle()
    }
  }

  // ------------------------------------------------------------------ panel

  KeyboardPanel {
    id: panel
    anchorItem: button
    owner: root
    bar: root.bar
    open: root.opened
    focusTarget: keyCatcher
    contentWidth: panel.fittedContentWidth(Style.space(460))
    contentHeight: panel.fittedContentHeight(column.implicitHeight, Style.space(720))

    // While a file is dragged out, only the card takes input, so the window
    // under the pointer can take the drop.
    mask: Region {
      x: root.dragging ? panel.cardOrigin.x : 0
      y: root.dragging ? panel.cardOrigin.y : 0
      width: root.dragging ? panel.contentWidth : panel.screenW
      height: root.dragging ? panel.contentHeight : panel.screenH
    }

    PanelKeyCatcher {
      id: keyCatcher
      anchors.fill: parent
      blocked: moveField.editing || folderField.editing || daysField.field.activeFocus
      onMoveRequested: function(dx, dy) {
        if (dy !== 0) root.moveCursor(dy)
        else if (dx !== 0) root.cycleFilter(dx > 0 ? 1 : -1)
      }
      onActivateRequested: if (root.keyboardNav && root.cursorIndex >= 0) root.expand(root.rows[root.cursorIndex])
      onCloseRequested: {
        if (root.expandedPath !== "") root.expandedPath = ""
        else root.close()
      }
      onDeleteRequested: root.trashFile(root.cursorFile)
      onTabRequested: function(direction) { root.switchPanel(direction) }
      onTextKey: function(t) {
        var k = t.toLowerCase()
        if (k === "o") root.openFile(root.cursorFile)
        else if (k === "f") root.revealFile(root.cursorFile)
        else if (k === "c") root.copyPath(root.cursorFile)
        else if (k === "y") root.copyFile(root.cursorFile)
        else if (k === "m" && root.cursorFile) root.moveFile(root.cursorFile, D.moveTargets(root.cursorFile, root.moveTo)[0])
        else if (k === "v") root.setFilter(root.filter === "old" ? "all" : "old")
        else if (k === "r" && root.service) root.service.rescan()
      }

      Flickable {
        id: panelFlick
        anchors.fill: parent
        contentWidth: width
        contentHeight: column.implicitHeight
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        flickableDirection: Flickable.VerticalFlick
        interactive: contentHeight > height && !root.dragging
        ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

        Column {
          id: column
          width: panelFlick.width
          spacing: Style.space(14)

          // ---------------------------------------------------------- hero
          Item {
            width: parent.width
            implicitHeight: Math.max(heroIcon.implicitHeight, heroLabels.implicitHeight, notifySwitch.implicitHeight)

            Text {
              id: heroIcon
              textFormat: Text.PlainText
              anchors.left: parent.left
              anchors.verticalCenter: parent.verticalCenter
              text: root.look.glyph
              color: root.look.tone === "urgent" ? root.urgent : (root.look.tone === "accent" ? Commons.Color.accent : root.fg)
              opacity: root.ready && root.scan.ok ? 1 : 0.45
              font.family: root.fontFamily
              font.pixelSize: Style.font.display + Style.space(4)
              Behavior on color { ColorAnimation { duration: Style.duration(180) } }
            }

            ToggleSwitch {
              id: notifySwitch
              checked: root.notifyDone
              foreground: root.fg
              accent: Commons.Color.accent
              anchors.right: parent.right
              anchors.verticalCenter: parent.verticalCenter
              onToggled: root.persist({ notify: !root.notifyDone })

              PanelToolTip {
                visible: notifySwitch.containsMouse
                text: root.notifyDone ? "Tell me when downloads finish: on" : "Tell me when downloads finish: off"
                fontFamily: root.fontFamily
              }
            }

            Column {
              id: heroLabels
              anchors.left: heroIcon.right
              anchors.leftMargin: Style.space(14)
              anchors.right: notifySwitch.left
              anchors.rightMargin: Style.space(12)
              anchors.verticalCenter: parent.verticalCenter
              spacing: Style.space(3)

              Row {
                width: parent.width
                spacing: Style.space(8)

                Text {
                  id: heroTitle
                  textFormat: Text.PlainText
                  text: "Downloads"
                  color: root.fg
                  font.family: root.fontFamily
                  font.pixelSize: Style.font.title
                  font.bold: true
                  anchors.verticalCenter: parent.verticalCenter
                }

                Rectangle {
                  visible: root.scan.display !== ""
                  width: Math.min(pillText.implicitWidth + Style.space(10), parent.width - heroTitle.width - Style.space(8))
                  height: pillText.implicitHeight + Style.space(4)
                  radius: Style.cornerRadius
                  color: "transparent"
                  border.width: 1
                  border.color: root.faint
                  anchors.verticalCenter: parent.verticalCenter

                  Text {
                    id: pillText
                    textFormat: Text.PlainText
                    anchors.centerIn: parent
                    width: Math.min(implicitWidth, parent.width - Style.space(10))
                    elide: Text.ElideMiddle
                    text: root.scan.display
                    color: root.dim
                    font.family: root.fontFamily
                    font.pixelSize: Style.font.caption
                  }
                }
              }

              Text {
                textFormat: Text.PlainText
                width: parent.width
                text: root.statusLine.toUpperCase()
                color: root.dangerCount > 0 || (root.ready && !root.scan.ok) ? root.urgent : root.dim
                font.family: root.fontFamily
                font.pixelSize: Style.font.caption
                font.bold: true
                font.letterSpacing: 1.1
                elide: Text.ElideRight
              }
            }
          }

          // ------------------------------------------------ messages
          Text {
            textFormat: Text.PlainText
            readonly property string message: root.service ? String(root.service.lastError || "") : ""
            visible: message !== "" && !root.busy
            width: parent.width
            wrapMode: Text.WordWrap
            text: message
            color: root.urgent
            font.family: root.fontFamily
            font.pixelSize: Style.font.caption
          }

          Text {
            textFormat: Text.PlainText
            readonly property string message: root.toast !== "" ? root.toast
              : (root.service && !root.busy ? String(root.service.notice || "") : "")
            visible: message !== ""
            width: parent.width
            wrapMode: Text.WordWrap
            text: message
            color: root.dim
            font.family: root.fontFamily
            font.pixelSize: Style.font.caption
          }

          // No folder: one card with the way forward.
          Rectangle {
            visible: root.ready && !root.scan.ok
            width: parent.width
            height: problemColumn.implicitHeight + Style.space(24)
            radius: Style.cornerRadius
            color: "transparent"
            border.width: 1
            border.color: root.faint

            Column {
              id: problemColumn
              anchors.left: parent.left
              anchors.right: parent.right
              anchors.verticalCenter: parent.verticalCenter
              anchors.margins: Style.space(12)
              spacing: Style.space(8)

              Text {
                textFormat: Text.PlainText
                width: parent.width
                wrapMode: Text.WordWrap
                text: root.scan.error !== "" ? root.scan.error : "The download folder could not be read."
                color: root.fg
                font.family: root.fontFamily
                font.pixelSize: Style.font.body
              }

              Text {
                textFormat: Text.PlainText
                width: parent.width
                wrapMode: Text.WordWrap
                text: root.folderSetting !== ""
                  ? "The folder in Settings, " + root.folderSetting + ", is not a folder. Clear it to use your XDG download folder."
                  : "Set a folder under Settings, or create ~/Downloads."
                color: root.dim
                font.family: root.fontFamily
                font.pixelSize: Style.font.caption
              }
            }
          }

          // ------------------------------------------------ turbo
          Column {
            id: turboSection
            visible: root.ready && root.turboOn && root.turboStage !== "starting"
            width: parent.width
            spacing: Style.space(10)

            Item {
              width: parent.width
              implicitHeight: turboHeader.implicitHeight

              PanelSectionHeader {
                id: turboHeader
                text: "TURBO"
                foreground: root.fg
                fontFamily: root.fontFamily
              }

              Text {
                textFormat: Text.PlainText
                anchors.right: turboChevron.visible ? turboChevron.left : parent.right
                anchors.rightMargin: turboChevron.visible ? Style.space(8) : 0
                anchors.verticalCenter: parent.verticalCenter
                width: Math.min(implicitWidth, Math.max(0, parent.width - Style.space(110)))
                horizontalAlignment: Text.AlignRight
                elide: Text.ElideRight
                text: D.turboLine(root.turbo).toUpperCase()
                color: root.turboStage === "stopped" || D.turboFailed(root.turbo) ? root.urgent
                  : (D.turboActive(root.turbo) > 0 ? Commons.Color.accent : root.dim)
                font.family: root.fontFamily
                font.pixelSize: Style.font.caption
                font.bold: true
                font.letterSpacing: 1.1
              }

              Text {
                id: turboChevron
                textFormat: Text.PlainText
                visible: root.turboStage === "ready"
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                text: root.turboHelpOpen ? D.GLYPH.up : D.GLYPH.down
                color: root.dim
                font.family: root.fontFamily
                font.pixelSize: Style.font.icon
              }

              MouseArea {
                anchors.fill: parent
                enabled: root.turboStage === "ready"
                cursorShape: enabled ? Qt.PointingHandCursor : Qt.ArrowCursor
                onClicked: root.turboHelpChoice = !root.turboHelpOpen
              }
            }

            // Not ready yet: what is missing and the way on.
            Rectangle {
              visible: root.turboCard !== null
              width: parent.width
              height: turboCardColumn.implicitHeight + Style.space(24)
              radius: Style.cornerRadius
              color: "transparent"
              border.width: 1
              border.color: root.turboStage === "stopped" ? root.urgent : root.faint

              Column {
                id: turboCardColumn
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                anchors.margins: Style.space(12)
                spacing: Style.space(8)

                Text {
                  textFormat: Text.PlainText
                  width: parent.width
                  wrapMode: Text.WordWrap
                  text: root.turboCard ? root.turboCard.title : ""
                  color: root.turboStage === "stopped" ? root.urgent : root.fg
                  font.family: root.fontFamily
                  font.pixelSize: Style.font.body
                }

                Text {
                  textFormat: Text.PlainText
                  width: parent.width
                  wrapMode: Text.WordWrap
                  text: root.turboCard ? root.turboCard.body : ""
                  color: root.dim
                  font.family: root.fontFamily
                  font.pixelSize: Style.font.caption
                }

                Flow {
                  width: parent.width
                  spacing: Style.space(6)

                  ActionButton {
                    visible: root.turboStage === "missing"
                    text: "Copy command"
                    iconText: D.GLYPH.copy
                    tooltipText: "Copy " + D.INSTALL_COMMAND + " to paste into a terminal"
                    onClicked: root.copyInstall()
                  }
                  ActionButton {
                    visible: root.turboStage === "setup"
                    text: root.turboBusy ? "Setting up" : "Set up Turbo"
                    iconText: D.GLYPH.turbo
                    enabled: !root.turboBusy
                    tooltipText: "Write aria2's config and start " + D.TURBO_UNIT
                    onClicked: if (root.service) root.service.setupTurbo()
                  }
                  ActionButton {
                    visible: root.turboStage === "stopped"
                    text: root.turboBusy ? "Starting" : "Start aria2"
                    iconText: D.GLYPH.play
                    enabled: !root.turboBusy
                    tooltipText: "systemctl --user enable --now " + D.TURBO_UNIT
                    onClicked: if (root.service) root.service.startTurbo()
                  }
                }
              }
            }

            // Connecting Firefox or Chrome, once.
            Column {
              visible: root.turboStage === "ready" && root.turboHelpOpen
              width: parent.width
              spacing: Style.space(6)

              Text {
                textFormat: Text.PlainText
                width: parent.width
                wrapMode: Text.WordWrap
                text: "Connect Firefox or Chrome once. After that, the browser hands its downloads to aria2, and the big ones get tuned."
                color: root.fg
                font.family: root.fontFamily
                font.pixelSize: Style.font.bodySmall
              }

              Repeater {
                model: D.addonSteps(root.turbo.port)
                Text {
                  required property var modelData
                  required property int index
                  textFormat: Text.PlainText
                  width: parent.width
                  wrapMode: Text.WordWrap
                  text: (index + 1) + ". " + modelData
                  color: root.dim
                  font.family: root.fontFamily
                  font.pixelSize: Style.font.caption
                }
              }

              Flow {
                width: parent.width
                spacing: Style.space(6)

                ActionButton {
                  text: "Firefox add-on"
                  iconText: D.GLYPH.addon
                  tooltipText: "Open Aria2 Integration on Firefox Add-ons"
                  onClicked: root.openAddon()
                }
                ActionButton {
                  text: "Chrome add-on"
                  iconText: D.GLYPH.addon
                  tooltipText: "Open Aria2 Integration on the Chrome Web Store"
                  onClicked: root.openChromeAddon()
                }
                ActionButton {
                  text: "Copy secret"
                  iconText: D.GLYPH.key
                  tooltipText: "Copy aria2's secret for the add-on's server settings"
                  onClicked: if (root.service) root.service.copySecret()
                }
                ActionButton {
                  text: "Copy Chrome's User-Agent"
                  iconText: D.GLYPH.key
                  tooltipText: "Copy it for the RPC Parameters in Chrome's add-on settings"
                  onClicked: root.copyChromeUa()
                }
              }
            }

            Column {
              visible: root.turboRows.length > 0
              width: parent.width
              spacing: Style.space(12)

              Repeater {
                model: turboModel
                TurboRow {
                  required property string gid
                  width: parent.width
                  d: root.turboRow(gid)
                }
              }
            }
          }

          PanelSeparator {
            visible: turboSection.visible
            foreground: root.fg
          }

          // ----------------------------------------------- overview
          Grid {
            id: stats
            visible: root.ready && root.scan.ok
            width: parent.width
            columns: 2
            columnSpacing: Style.space(12)
            rowSpacing: Style.space(10)
            readonly property real cell: (width - columnSpacing) / 2

            Stat {
              caption: "NEWEST"
              value: root.newest ? root.newest.name : "Nothing yet"
              sub: root.newest ? D.detail(root.newest, root.now) : ""
              hint: root.newest ? "Click to show its safety check" : ""
              onActivated: if (root.newest) {
                if (root.filter !== "all") root.setFilter("all")
                root.expand(root.newest)
              }
            }
            Stat {
              caption: "SAFETY"
              value: root.dangerCount > 0 ? root.dangerCount + " danger"
                : (root.lookCount > 0 ? root.lookCount + " to look at" : "Nothing flagged")
              sub: "A static look at the bytes"
              alert: root.dangerCount > 0
              hint: root.dangerCount + root.lookCount > 0 ? "Click to list them" : ""
              onActivated: if (root.dangerCount + root.lookCount > 0) root.setFilter("look")
            }
            Stat {
              caption: "FOLDER"
              value: root.scan.total + (root.scan.total === 1 ? " item" : " items")
              sub: D.bytes(D.totalBytes(root.scan.files)) + (root.scan.partials > 0 ? " · " + root.scan.partials + " downloading" : "")
              hint: "Click to open the folder (F)"
              onActivated: root.revealFile({})
            }
            Stat {
              caption: "CLEANUP"
              value: root.scan.old.count > 0 ? root.scan.old.count + " older than " + root.scan.old.days + "d" : "Nothing old"
              sub: root.scan.old.count > 0 ? D.bytes(root.scan.old.bytes) + " · review, never auto-deleted" : "Older than " + root.oldDays + " days counts"
              hint: root.scan.old.count > 0 ? "Click to review them (V)" : ""
              onActivated: if (root.scan.old.count > 0) root.setFilter(root.filter === "old" ? "all" : "old")
            }
          }

          // ------------------------------------------------ files
          PanelSeparator {
            visible: root.ready && root.scan.ok
            foreground: root.fg
          }

          Column {
            visible: root.ready && root.scan.ok
            width: parent.width
            spacing: Style.space(10)

            PanelSectionHeader {
              text: "FILES"
              foreground: root.fg
              fontFamily: root.fontFamily
            }

            ButtonGroup {
              options: D.FILTERS
              value: root.filter
              foreground: root.fg
              fontFamily: root.fontFamily
              fontSize: Style.font.bodySmall
              focusable: false
              onChanged: function(value) { root.setFilter(value) }
            }

            Text {
              textFormat: Text.PlainText
              visible: root.filter === "old" && root.scan.old.count > 0
              width: parent.width
              wrapMode: Text.WordWrap
              text: D.oldLine(root.scan.old) + ". Nothing is deleted unless you trash it here."
              color: root.dim
              font.family: root.fontFamily
              font.pixelSize: Style.font.caption
            }

            Text {
              textFormat: Text.PlainText
              visible: root.rows.length === 0
              width: parent.width
              wrapMode: Text.WordWrap
              text: root.scan.total === 0 ? "Nothing in " + root.scan.display + "."
                : (root.filter === "new" ? "Nothing new since you last looked."
                : (root.filter === "look" ? "Nothing flagged." : (root.filter === "old" ? "Nothing older than " + root.oldDays + " days." : "Nothing here.")))
              color: root.dim
              font.family: root.fontFamily
              font.pixelSize: Style.font.caption
            }

            Column {
              width: parent.width
              spacing: Style.space(2)

              Repeater {
                model: root.rows
                FileRow {
                  required property var modelData
                  required property int index
                  width: parent.width
                  f: modelData
                  navIndex: index
                }
              }
            }

            Text {
              textFormat: Text.PlainText
              visible: root.scan.hidden > 0
              width: parent.width
              text: root.scan.hidden + " older items not listed"
              color: root.faint
              font.family: root.fontFamily
              font.pixelSize: Style.font.caption
            }

            Text {
              textFormat: Text.PlainText
              visible: root.rows.length > 0
              width: parent.width
              wrapMode: Text.WordWrap
              text: "Click a file for its safety check. Drag it into any window to hand it over."
              color: root.faint
              font.family: root.fontFamily
              font.pixelSize: Style.font.caption
            }
          }

          // ------------------------------------------------- settings
          PanelSeparator {
            visible: root.ready
            foreground: root.fg
          }

          Column {
            visible: root.ready
            width: parent.width
            spacing: Style.space(10)

            Item {
              width: parent.width
              implicitHeight: settingsHeader.implicitHeight

              PanelSectionHeader {
                id: settingsHeader
                text: "SETTINGS"
                foreground: root.fg
                fontFamily: root.fontFamily
              }

              Text {
                textFormat: Text.PlainText
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                text: root.settingsOpen ? D.GLYPH.up : D.GLYPH.down
                color: root.dim
                font.family: root.fontFamily
                font.pixelSize: Style.font.icon
              }

              MouseArea {
                anchors.fill: parent
                cursorShape: Qt.PointingHandCursor
                onClicked: {
                  root.settingsOpen = !root.settingsOpen
                  if (root.settingsOpen) root.scrollIntoView(settingsHeader)
                }
              }
            }

            Column {
              visible: root.settingsOpen
              width: parent.width
              spacing: Style.space(10)

              OptionToggle {
                label: "Tell me when downloads finish"
                description: "One notification per download, with its verdict. Torrents are left to the qBittorrent plugin."
                checked: root.notifyDone
                onClicked: root.persist({ notify: !root.notifyDone })
              }

              OptionToggle {
                label: "Turbo downloads"
                description: "Big downloads through aria2, over many connections. Off hides Turbo here; aria2 keeps running until you stop " + D.TURBO_UNIT + "."
                checked: root.turboOn
                onClicked: root.persist({ turbo: !root.turboOn })
              }

              OptionToggle {
                label: "Count new downloads in the bar"
                description: "The number beside the glyph until you open this panel"
                checked: root.showCount
                onClicked: root.persist({ showCount: !root.showCount })
              }

              NumberField {
                id: daysField
                width: parent.width
                label: "Old after (days)"
                value: root.oldDays
                from: 1
                to: 3650
                foreground: root.fg
                accent: Commons.Color.accent
                fontFamily: root.fontFamily
                onModified: function(value) { if (value >= 1 && value <= 3650) root.persist({ oldDays: value }) }
              }

              SettingField {
                id: folderField
                label: "Download folder"
                placeholder: "Your XDG download folder"
                current: root.folderSetting
                onCommitted: function(text) { root.persist({ folder: text }) }
              }

              SettingField {
                id: moveField
                label: "Move to"
                placeholder: "~/Work"
                current: root.moveTo
                onCommitted: function(text) { root.persist({ moveTo: text === "" ? "~/Work" : text }) }
              }
            }

            Text {
              textFormat: Text.PlainText
              width: parent.width
              wrapMode: Text.WordWrap
              text: "The safety check reads a file's bytes and never runs it. It is a quick static look, not an antivirus."
              color: root.faint
              font.family: root.fontFamily
              font.pixelSize: Style.font.caption
            }
          }
        }
      }
    }
  }

  // ------------------------------------------------------------- components

  component Stat: Item {
    id: stat
    property string caption: ""
    property string value: ""
    property string sub: ""
    property string hint: ""
    property bool alert: false
    signal activated()

    width: stats.cell
    implicitHeight: statColumn.implicitHeight

    Column {
      id: statColumn
      width: parent.width
      spacing: Style.space(2)

      Text {
        textFormat: Text.PlainText
        width: parent.width
        text: stat.caption
        color: root.dim
        font.family: root.fontFamily
        font.pixelSize: Style.font.caption
        font.bold: true
        font.letterSpacing: 1.1
      }

      Text {
        textFormat: Text.PlainText
        width: parent.width
        text: stat.value
        color: stat.alert ? root.urgent : root.fg
        font.family: root.fontFamily
        font.pixelSize: Style.font.subtitle
        elide: Text.ElideMiddle
      }

      Text {
        textFormat: Text.PlainText
        visible: stat.sub !== ""
        width: parent.width
        text: stat.sub
        color: stat.alert ? root.urgent : root.dim
        font.family: root.fontFamily
        font.pixelSize: Style.font.caption
        wrapMode: Text.WordWrap
        maximumLineCount: 2
        elide: Text.ElideRight
      }
    }

    MouseArea {
      id: statMouse
      anchors.fill: parent
      hoverEnabled: stat.hint !== ""
      cursorShape: stat.hint.indexOf("Click") === 0 ? Qt.PointingHandCursor : Qt.ArrowCursor
      onClicked: stat.activated()
    }

    PanelToolTip {
      visible: statMouse.containsMouse && stat.hint !== ""
      text: stat.hint
      fontFamily: root.fontFamily
    }
  }

  component OptionToggle: Toggle {
    width: parent ? parent.width : implicitWidth
    foreground: root.fg
    accent: Commons.Color.accent
    fontFamily: root.fontFamily
    titleSize: Style.font.body
  }

  // A labelled one-line path field. Enter saves; Esc gives the keys back to
  // the panel. A path must start with ~ or /; empty means the default.
  component SettingField: Column {
    id: sf
    property string label: ""
    property string placeholder: ""
    property string current: ""
    readonly property bool editing: input.activeFocus
    signal committed(string text)

    width: parent ? parent.width : implicitWidth
    spacing: Style.space(4)

    function commit() {
      var v = input.text.replace(/^\s+|\s+$/g, "")
      if (v !== "" && (!/^(~|\/)/.test(v) || /[\n\r\u0000]/.test(v) || v.length > 1000)) {
        root.say("A folder starts with ~ or /")
        input.text = sf.current
      } else if (v !== sf.current) {
        sf.committed(v)
        root.say(sf.label + " saved")
      }
      keyCatcher.forceActiveFocus()
    }

    Text {
      textFormat: Text.PlainText
      text: sf.label
      color: root.fg
      font.family: root.fontFamily
      font.pixelSize: Style.font.body
    }

    TextField {
      id: input
      width: parent.width
      text: sf.current
      placeholderText: sf.placeholder
      foreground: root.fg
      accent: Commons.Color.accent
      font.family: root.fontFamily
      font.pixelSize: Style.font.bodySmall
      onAccepted: sf.commit()
      Keys.onEscapePressed: {
        input.text = sf.current
        keyCatcher.forceActiveFocus()
      }
      onActiveFocusChanged: if (!activeFocus && input.text !== sf.current) sf.commit()
    }
  }

  component Chip: Rectangle {
    id: chipItem
    property string verdict: "safe"
    readonly property var info: D.chip(verdict)
    readonly property color tone: root.toneColor(info.tone)
    width: chipLabel.implicitWidth + Style.space(12)
    height: chipLabel.implicitHeight + Style.space(4)
    radius: Style.cornerRadius
    color: verdict === "safe" ? "transparent" : Qt.rgba(tone.r, tone.g, tone.b, 0.14)
    border.width: 1
    border.color: verdict === "safe" ? root.faint : tone

    Text {
      id: chipLabel
      textFormat: Text.PlainText
      anchors.centerIn: parent
      text: chipItem.info.label
      color: chipItem.tone
      font.family: root.fontFamily
      font.pixelSize: Style.font.caption
      font.bold: chipItem.verdict !== "safe"
    }
  }

  component ActionButton: Button {
    bordered: true
    foreground: root.fg
    fontFamily: root.fontFamily
    fontSize: Style.font.caption
    iconSize: Style.font.bodySmall
    horizontalPadding: Style.space(8)
    verticalPadding: Style.space(4)
  }

  // One Turbo download: name and speed, progress, the detail line, what the
  // tuner is doing, and its buttons.
  component TurboRow: Item {
    id: tr
    property var d: null
    readonly property bool armed: !!d && root.turboArmed === d.gid
    readonly property string status: d ? d.status : ""
    readonly property string tune: D.tuneText(d)
    readonly property color tone: status === "error" ? root.urgent : (status === "active" ? Commons.Color.accent : root.dim)

    implicitHeight: trColumn.implicitHeight

    Column {
      id: trColumn
      width: parent.width
      spacing: Style.space(4)

      Item {
        width: parent.width
        implicitHeight: Math.max(trName.implicitHeight, trRight.implicitHeight)

        Text {
          id: trName
          textFormat: Text.PlainText
          anchors.left: parent.left
          anchors.right: trRight.left
          anchors.rightMargin: Style.space(10)
          anchors.verticalCenter: parent.verticalCenter
          elide: Text.ElideMiddle
          text: tr.d ? tr.d.name : ""
          color: tr.status === "error" ? root.urgent : root.fg
          font.family: root.fontFamily
          font.pixelSize: Style.font.body
        }

        Text {
          id: trRight
          textFormat: Text.PlainText
          anchors.right: parent.right
          anchors.verticalCenter: parent.verticalCenter
          text: D.turboRight(tr.d)
          color: tr.tone
          font.family: root.fontFamily
          font.pixelSize: Style.font.bodySmall
          font.bold: tr.status === "active"
        }
      }

      Rectangle {
        width: parent.width
        height: Style.space(4)
        radius: height / 2
        color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.12)

        Rectangle {
          width: parent.width * D.progress(tr.d)
          height: parent.height
          radius: height / 2
          color: tr.tone
          Behavior on width { NumberAnimation { duration: Style.duration(260) } }
        }
      }

      Text {
        textFormat: Text.PlainText
        width: parent.width
        wrapMode: Text.WordWrap
        text: D.turboDetail(tr.d)
        color: tr.status === "error" ? root.urgent : root.dim
        font.family: root.fontFamily
        font.pixelSize: Style.font.caption
      }

      Text {
        textFormat: Text.PlainText
        visible: tr.tune !== ""
        width: parent.width
        wrapMode: Text.WordWrap
        text: tr.tune
        color: root.faint
        font.family: root.fontFamily
        font.pixelSize: Style.font.caption
      }

      Flow {
        width: parent.width
        spacing: Style.space(6)

        ActionButton {
          visible: tr.status === "active" || tr.status === "waiting"
          text: "Pause"
          iconText: D.GLYPH.pause
          tooltipText: "Pause it; aria2 keeps what it has"
          onClicked: root.turboDo("pause", tr.d)
        }
        ActionButton {
          visible: tr.status === "paused"
          text: "Resume"
          iconText: D.GLYPH.play
          tooltipText: "Carry on where it stopped"
          onClicked: root.turboDo("resume", tr.d)
        }
        ActionButton {
          visible: tr.status === "error"
          text: "Retry"
          iconText: D.GLYPH.retry
          tooltipText: "Start it again with the same link and cookies, keeping what it has"
          onClicked: root.turboDo("retry", tr.d)
        }
        ActionButton {
          text: tr.armed ? "Really cancel" : "Cancel"
          iconText: D.GLYPH.cancel
          foreground: tr.armed ? root.urgent : root.fg
          tooltipText: tr.armed ? "Click again to stop it and delete the unfinished file"
            : "Stop it and delete the unfinished file; press twice"
          onClicked: root.cancelTurbo(tr.d)
        }
      }
    }
  }

  component FileRow: CursorSurface {
    id: rowItem
    property var f: null
    property int navIndex: -1
    readonly property bool expanded: !!f && root.expandedPath === f.path
    readonly property bool pending: root.busy && !!root.service && !!f && root.service.actionTarget === f.path
    readonly property color tone: !f ? root.dim : root.toneColor(D.chip(f.verdict).tone)
    readonly property bool fresh: !!f && D.isNew(f, root.seenAt)

    hasCursor: (root.keyboardNav && root.cursorIndex === navIndex) || expanded
    foreground: root.fg
    implicitHeight: rowHead.height + (expanded ? sheetColumn.implicitHeight + Style.space(10) : 0) + Style.space(12)
    opacity: pending ? 0.5 : 1
    onHasCursorChanged: if (hasCursor && root.keyboardNav) root.scrollIntoView(rowItem)

    // Drag-out: a real Wayland drag of the file (text/uri-list), started
    // from the row's head after a short move.
    Drag.active: rowDrag.active
    Drag.dragType: Drag.Automatic
    Drag.supportedActions: Qt.CopyAction
    Drag.proposedAction: Qt.CopyAction
    Drag.mimeData: ({
      "text/uri-list": rowItem.f ? D.fileUrl(rowItem.f.path) + "\r\n" : "",
      "text/plain": rowItem.f ? rowItem.f.path : ""
    })
    Drag.onDragStarted: root.dragging = true
    // Where the file went is never reported on Wayland, so a finished drag
    // simply ends the errand and closes the panel.
    Drag.onDragFinished: {
      root.dragging = false
      root.close()
    }

    Item {
      id: rowHead
      anchors.left: parent.left
      anchors.right: parent.right
      anchors.top: parent.top
      anchors.topMargin: Style.space(6)
      height: headColumn.implicitHeight

      DragHandler {
        id: rowDrag
        target: null
        acceptedButtons: Qt.LeftButton
        dragThreshold: Style.space(8)
        grabPermissions: PointerHandler.TakeOverForbidden
        enabled: !!rowItem.f && !rowItem.f.isLink
      }

      MouseArea {
        id: rowMouse
        anchors.fill: parent
        hoverEnabled: true
        cursorShape: rowDrag.active ? Qt.ClosedHandCursor : Qt.PointingHandCursor
        onEntered: {
          root.keyboardNav = true
          root.cursorIndex = rowItem.navIndex
        }
        onClicked: root.expand(rowItem.f)
        onDoubleClicked: root.openFile(rowItem.f)
      }

      PanelToolTip {
        visible: rowMouse.containsMouse && !rowDrag.active && !!rowItem.f
        text: rowItem.f ? D.plain((D.originTip(rowItem.f) !== "" ? D.originTip(rowItem.f) + "\n" : "")
          + (D.tookLine(rowItem.f) !== "" ? D.tookLine(rowItem.f) + "\n" : "")
          + "Click for the safety check, double-click to " + D.openLabel(rowItem.f).toLowerCase(), 500, true) : ""
        fontFamily: root.fontFamily
      }

      Text {
        id: rowGlyph
        textFormat: Text.PlainText
        anchors.left: parent.left
        anchors.leftMargin: Style.space(8)
        anchors.top: parent.top
        width: Style.space(20)
        horizontalAlignment: Text.AlignHCenter
        text: rowItem.f ? D.iconFor(rowItem.f) : ""
        color: rowItem.f && rowItem.f.verdict !== "safe" ? rowItem.tone : (rowItem.fresh ? Commons.Color.accent : root.dim)
        font.family: root.fontFamily
        font.pixelSize: Style.font.icon
      }

      Chip {
        id: rowChip
        anchors.right: parent.right
        anchors.rightMargin: Style.space(8)
        anchors.top: parent.top
        verdict: rowItem.f ? rowItem.f.verdict : "safe"
      }

      Column {
        id: headColumn
        anchors.left: rowGlyph.right
        anchors.leftMargin: Style.space(8)
        anchors.right: rowChip.left
        anchors.rightMargin: Style.space(8)
        spacing: Style.space(3)

        Text {
          textFormat: Text.PlainText
          width: parent.width
          text: rowItem.f ? rowItem.f.name : ""
          color: root.fg
          font.family: root.fontFamily
          font.pixelSize: Style.font.body
          font.bold: rowItem.fresh
          elide: Text.ElideMiddle
        }

        Text {
          textFormat: Text.PlainText
          width: parent.width
          text: D.detail(rowItem.f, root.now)
          color: root.dim
          font.family: root.fontFamily
          font.pixelSize: Style.font.caption
          elide: Text.ElideRight
        }

        Text {
          textFormat: Text.PlainText
          visible: !!rowItem.f && rowItem.f.verdict !== "safe" && !rowItem.expanded
          width: parent.width
          text: rowItem.f ? rowItem.f.summary : ""
          color: rowItem.tone
          font.family: root.fontFamily
          font.pixelSize: Style.font.caption
          elide: Text.ElideRight
        }
      }
    }

    // ------------------------------------------------- the safety sheet
    Column {
      id: sheetColumn
      visible: rowItem.expanded
      anchors.left: parent.left
      anchors.right: parent.right
      anchors.top: rowHead.bottom
      anchors.topMargin: Style.space(10)
      anchors.leftMargin: Style.space(36)
      anchors.rightMargin: Style.space(8)
      spacing: Style.space(8)

      readonly property var full: rowItem.expanded && root.sheet && root.sheet.ok ? root.sheet : null
      readonly property var reasons: full ? full.reasons : (rowItem.f ? rowItem.f.reasons : [])

      Text {
        textFormat: Text.PlainText
        width: parent.width
        wrapMode: Text.WordWrap
        text: rowItem.f ? (rowItem.f.label + (sheetColumn.full && sheetColumn.full.lines > 0 ? " · " + sheetColumn.full.lines + " lines" : "")
          + (rowItem.f.embedded > 0 ? " · " + D.bytes(rowItem.f.embedded) + " embedded" : "")) : ""
        color: root.fg
        font.family: root.fontFamily
        font.pixelSize: Style.font.bodySmall
        font.bold: true
      }

      Text {
        textFormat: Text.PlainText
        visible: text !== ""
        width: parent.width
        wrapMode: Text.WordWrap
        text: D.tookLine(rowItem.f)
        color: root.dim
        font.family: root.fontFamily
        font.pixelSize: Style.font.caption
      }

      Text {
        textFormat: Text.PlainText
        visible: sheetColumn.reasons.length === 0
        width: parent.width
        wrapMode: Text.WordWrap
        text: "Nothing on the red-flag list."
        color: root.dim
        font.family: root.fontFamily
        font.pixelSize: Style.font.caption
      }

      Repeater {
        model: sheetColumn.reasons
        Column {
          required property var modelData
          width: sheetColumn.width
          spacing: Style.space(2)

          Row {
            width: parent.width
            spacing: Style.space(6)

            Rectangle {
              width: Style.space(6)
              height: width
              radius: width / 2
              y: Math.max(0, Math.round(reasonText.font.pixelSize * 0.7 - width / 2))
              color: modelData.level === "danger" ? root.urgent : (modelData.level === "caution" ? Commons.Color.accent : root.faint)
            }

            Text {
              id: reasonText
              textFormat: Text.PlainText
              width: parent.width - Style.space(12)
              wrapMode: Text.WordWrap
              text: modelData.text
              color: modelData.level === "info" ? root.dim : root.fg
              font.family: root.fontFamily
              font.pixelSize: Style.font.caption
            }
          }

          Repeater {
            model: modelData.lines || []
            Text {
              required property var modelData
              textFormat: Text.PlainText
              x: Style.space(12)
              width: sheetColumn.width - Style.space(12)
              elide: Text.ElideRight
              text: (modelData.n > 0 ? String(modelData.n).padStart(4, " ") + "  " : "      ") + modelData.text
              color: root.dim
              font.family: root.fontFamily
              font.pixelSize: Style.font.caption
            }
          }

          Text {
            textFormat: Text.PlainText
            visible: (modelData.more || 0) > 0
            x: Style.space(12)
            text: "      and " + modelData.more + " more"
            color: root.faint
            font.family: root.fontFamily
            font.pixelSize: Style.font.caption
          }
        }
      }

      Text {
        textFormat: Text.PlainText
        visible: rowItem.expanded && !sheetColumn.full
        width: parent.width
        text: root.sheet && !root.sheet.ok ? root.sheet.error : "Reading the matching lines…"
        color: root.faint
        font.family: root.fontFamily
        font.pixelSize: Style.font.caption
      }

      Text {
        textFormat: Text.PlainText
        width: parent.width
        // A link has no spaces to wrap at: it breaks anywhere rather than
        // run past the card.
        wrapMode: Text.Wrap
        text: (rowItem.f && rowItem.f.origin.url !== "" ? D.shortUrl(rowItem.f.origin.url, 160) + "\n" : "")
          + "A quick static check of its bytes, not an antivirus. Nothing was run."
        color: root.faint
        font.family: root.fontFamily
        font.pixelSize: Style.font.caption
      }

      Flow {
        width: parent.width
        spacing: Style.space(6)

        ActionButton {
          readonly property string how: D.openAction(rowItem.f)
          text: D.openLabel(rowItem.f)
          iconText: how === "text" ? D.GLYPH.text : D.GLYPH.open
          visible: how !== "sheet"
          tooltipText: D.openLabel(rowItem.f) + (how === "text" ? " in less, so nothing runs (O)" : " (O)")
          onClicked: root.openFile(rowItem.f)
        }
        ActionButton {
          text: "Show in folder"
          iconText: D.GLYPH.reveal
          tooltipText: "Open the download folder (F)"
          onClicked: root.revealFile(rowItem.f)
        }
        ActionButton {
          text: "Copy path"
          iconText: D.GLYPH.copy
          tooltipText: "Copy the full path (C)"
          onClicked: root.copyPath(rowItem.f)
        }
        ActionButton {
          text: "Copy file"
          iconText: D.GLYPH.copyFile
          tooltipText: "Copy it as a file, to paste into a file manager or chat (Y)"
          onClicked: root.copyFile(rowItem.f)
        }
        Repeater {
          model: D.moveTargets(rowItem.f, root.moveTo)
          ActionButton {
            required property var modelData
            required property int index
            text: "To " + D.shortFolder(modelData)
            iconText: D.GLYPH.move
            enabled: !root.busy
            tooltipText: "Move it to " + modelData + (index === 0 ? " (M)" : "")
            onClicked: root.moveFile(rowItem.f, modelData)
          }
        }
        ActionButton {
          readonly property bool armed: !!rowItem.f && root.trashArmed === rowItem.f.path
          text: armed ? "Really trash" : "Trash"
          iconText: D.GLYPH.trash
          foreground: armed ? root.urgent : root.fg
          enabled: !root.busy
          tooltipText: armed ? "Click again to move it to the Trash" : "Move it to the Trash; press twice (X)"
          onClicked: root.trashFile(rowItem.f)
        }
      }
    }
  }
}
