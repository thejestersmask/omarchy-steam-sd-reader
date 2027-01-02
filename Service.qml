import QtQuick
import Quickshell
import Quickshell.Io
import "Model.js" as Model

Item {
  id: root

  property var shell: null
  property var manifest: null
  property string omarchyPath: ""
  property var settings: ({})

  property var cards: []
  property var unmountedCandidates: []
  property bool steamInstalled: false
  property string steamVdfPath: ""
  property bool scanning: false
  property bool busy: false
  property date lastUpdated: new Date(0)
  property string lastError: ""
  property string actionStatus: ""
  property string selectedCardUuid: ""

  readonly property bool includeUsb: boolSetting("includeUsb", true)
  readonly property bool hideRuntimeTools: boolSetting("hideRuntimeTools", true)
  readonly property bool notifyOnInsert: boolSetting("notifyOnInsert", true)
  readonly property bool autoLinkSteam: boolSetting("autoLinkSteam", false)
  readonly property bool showBarCount: boolSetting("showBarCount", true)

  readonly property var mountedCards: Model.mountedCards(cards)
  readonly property int mountedCardCount: mountedCards.length
  readonly property int totalGames: Model.totalGamesCount(cards, hideRuntimeTools)
  readonly property int mountedGameCount: Model.mountedGamesCount(cards, hideRuntimeTools)

  readonly property string backendScriptPath: decodeURIComponent(
    Qt.resolvedUrl("scripts/steam-sd-reader-backend.py").toString().replace(/^file:\/\//, "")
  )

  property bool _initialized: false
  property bool _destroying: false
  property double _watchStartedAt: 0
  property int _quickExits: 0
  property string _scanOutput: ""
  property string _scanError: ""
  property var _actionQueue: []
  property var _currentAction: null
  property string _actionOutput: ""
  property string _actionError: ""

  function boolSetting(name, fallback) {
    var value = settings ? settings[name] : undefined
    if (value === undefined || value === null) return fallback
    return value === true || value === "true" || value === 1
  }

  function baseFlags() {
    var flags = []
    if (!includeUsb) flags.push("--no-usb")
    if (autoLinkSteam) flags.push("--auto-link")
    return flags
  }

  function backendCommand(subcommandArgs) {
    var cmd = ["python3", backendScriptPath]
    var flags = baseFlags()
    for (var i = 0; i < flags.length; i++) cmd.push(flags[i])
    for (var j = 0; j < subcommandArgs.length; j++) cmd.push(String(subcommandArgs[j]))
    return cmd
  }

  function setSelectedCardUuid(uuid) {
    selectedCardUuid = String(uuid || "")
  }

  function ensureSelectedCardExists() {
    if (selectedCardUuid === "") return
    if (Model.cardByUuid(cards, selectedCardUuid) === null) {
      selectedCardUuid = ""
    }
  }

  function applySnapshot(raw) {
    var parsed = Model.parseSnapshot(raw)
    if (!parsed.ok) {
      lastError = parsed.error
      return
    }
    var prevCards = cards
    cards = parsed.cards
    unmountedCandidates = parsed.unmountedCandidates
    steamInstalled = parsed.steamInstalled
    steamVdfPath = parsed.steamVdfPath
    lastUpdated = new Date()
    lastError = ""
    ensureSelectedCardExists()

    if (_initialized && notifyOnInsert) {
      var newlyMounted = Model.detectNewlyMountedCards(prevCards, cards)
      for (var i = 0; i < newlyMounted.length; i++) {
        notifyCardInserted(newlyMounted[i])
      }
    }
    _initialized = true
  }

  function notifyCardInserted(card) {
    var payload = Model.notificationPayload(card, hideRuntimeTools)
    if (!payload) return
    Quickshell.execDetached(["notify-send", "-a", "Steam SD Reader", "-i", "drive-removable-media", payload.title, payload.body])
  }

  function showStatus(message) {
    actionStatus = String(message || "")
    if (actionStatus !== "") actionStatusTimer.restart()
  }

  function restartWatcher() {
    watchReconnectTimer.stop()
    if (watchProcess.running) {
      watchProcess.running = false
    }
    watchProcess.command = backendCommand(["watch"])
    _watchStartedAt = Date.now()
    watchProcess.running = true
  }

  onIncludeUsbChanged: if (_initialized) restartWatcher()
  onAutoLinkSteamChanged: if (_initialized) restartWatcher()

  Component.onCompleted: {
    restartWatcher()
  }

  Component.onDestruction: {
    _destroying = true
    watchReconnectTimer.stop()
    scanAfterActionTimer.stop()
    watchProcess.running = false
    scanProcess.running = false
    actionProcess.running = false
  }

  function scan() {
    if (scanning || scanProcess.running) return
    scanning = true
    lastError = ""
    _scanOutput = ""
    _scanError = ""
    scanProcess.command = backendCommand(["scan"])
    scanProcess.running = true
  }

  function mountDevice(devicePath) {
    var dev = String(devicePath || "").trim()
    if (dev === "") return
    enqueueAction({
      command: backendCommand(["mount", dev]),
      pending: "Mounting SD card…",
      done: "Mounted SD card",
      failure: "Could not mount SD card"
    })
  }

  function ejectCard(uuid) {
    var card = Model.cardByUuid(cards, uuid)
    if (!card || !card.mounted || !card.device) return
    enqueueAction({
      command: backendCommand(["eject", String(card.device)]),
      pending: "Ejecting " + card.name + "…",
      done: "Safely ejected " + card.name,
      failure: "Could not eject " + card.name
    })
  }

  function renameCard(uuid, newName) {
    var trimmed = String(newName || "").trim()
    if (!uuid || trimmed === "") return
    enqueueAction({
      command: backendCommand(["rename", String(uuid), trimmed]),
      pending: "Renaming card…",
      done: "Renamed to " + trimmed,
      failure: "Could not rename card"
    })
  }

  function forgetCard(uuid) {
    var card = Model.cardByUuid(cards, uuid)
    if (!card || card.mounted) return
    if (selectedCardUuid === String(uuid)) selectedCardUuid = ""
    enqueueAction({
      command: backendCommand(["forget", String(uuid)]),
      pending: "Removing card from catalog…",
      done: "Removed " + card.name,
      failure: "Could not remove card"
    })
  }

  function linkSteamLibrary(uuid) {
    var card = Model.cardByUuid(cards, uuid)
    if (!card || !card.mounted) return
    enqueueAction({
      command: backendCommand(["link", String(uuid)]),
      pending: "Linking " + card.name + " to Steam…",
      done: "Linked to Steam (restart Steam to refresh)",
      failure: "Could not link Steam library"
    })
  }

  function unlinkSteamLibrary(uuid) {
    var card = Model.cardByUuid(cards, uuid)
    if (!card || !card.mounted) return
    enqueueAction({
      command: backendCommand(["unlink", String(uuid)]),
      pending: "Unlinking " + card.name + " from Steam…",
      done: "Unlinked from Steam",
      failure: "Could not unlink Steam library"
    })
  }

  function launchGame(appId, gameName) {
    var cleanId = String(appId || "").trim()
    if (!/^\d+$/.test(cleanId)) {
      lastError = "Cannot launch: missing Steam AppID"
      return false
    }
    Quickshell.execDetached(["steam", "steam://rungameid/" + cleanId])
    showStatus("Launching " + (gameName ? String(gameName) : ("App " + cleanId)) + "…")
    return true
  }

  function openFolder(folderPath) {
    var target = String(folderPath || "").trim()
    if (target === "" || target.charAt(0) !== "/" || /[\x00-\x1f\x7f]/.test(target)) return
    Quickshell.execDetached(["xdg-open", target])
  }

  function enqueueAction(action) {
    var queue = _actionQueue.slice()
    queue.push(action)
    _actionQueue = queue
    runNextAction()
  }

  function runNextAction() {
    if (actionProcess.running || _actionQueue.length === 0) return
    var queue = _actionQueue.slice()
    _currentAction = queue.shift()
    _actionQueue = queue
    _actionOutput = ""
    _actionError = ""
    busy = true
    actionStatusTimer.stop()
    actionStatus = _currentAction.pending
    actionProcess.command = _currentAction.command
    actionProcess.running = true
  }

  function finishAction(exitCode, stdout, stderr) {
    var parsed = Model.parseActionResult(stdout || stderr, _currentAction ? _currentAction.failure : "Action failed")
    if (exitCode !== 0 || !parsed.ok) {
      lastError = parsed.error
      actionStatus = parsed.error
    } else {
      lastError = ""
      actionStatus = _currentAction ? _currentAction.done : "Done"
    }
    actionStatusTimer.restart()
    _currentAction = null
    busy = _actionQueue.length > 0
    if (_actionQueue.length > 0) {
      runNextAction()
    } else {
      scanAfterActionTimer.restart()
    }
  }

  Timer {
    id: actionStatusTimer
    interval: 3200
    repeat: false
    onTriggered: root.actionStatus = ""
  }

  Timer {
    id: scanAfterActionTimer
    interval: 250
    repeat: false
    onTriggered: root.scan()
  }

  Timer {
    id: watchReconnectTimer
    interval: 2000
    repeat: false
    onTriggered: {
      root._watchStartedAt = Date.now()
      watchProcess.command = root.backendCommand(["watch"])
      watchProcess.running = true
    }
  }

  Process {
    id: watchProcess
    running: false
    command: []
    stdout: SplitParser {
      onRead: function(line) {
        if (String(line || "").trim() !== "") root.applySnapshot(line)
      }
    }
    onExited: function() {
      if (root._destroying) return
      root._quickExits = (Date.now() - root._watchStartedAt) < 1500 ? root._quickExits + 1 : 0
      watchReconnectTimer.interval = Math.min(60000, 2000 * Math.pow(2, Math.max(0, root._quickExits - 2)))
      watchReconnectTimer.start()
    }
  }

  Process {
    id: scanProcess
    running: false
    command: []
    stdout: SplitParser {
      splitMarker: ""
      onRead: function(chunk) { root._scanOutput += chunk }
    }
    stderr: SplitParser {
      splitMarker: ""
      onRead: function(chunk) { root._scanError += chunk }
    }
    onExited: function(exitCode) {
      root.scanning = false
      if (root._destroying) return
      var stdout = String(root._scanOutput || "")
      var stderr = String(root._scanError || "")
      if (exitCode !== 0) {
        root.lastError = stderr.trim() || "Steam SD Reader scan failed"
        return
      }
      root.applySnapshot(stdout)
    }
  }

  Process {
    id: actionProcess
    running: false
    command: []
    stdout: SplitParser {
      splitMarker: ""
      onRead: function(chunk) { root._actionOutput += chunk }
    }
    stderr: SplitParser {
      splitMarker: ""
      onRead: function(chunk) { root._actionError += chunk }
    }
    onExited: function(exitCode) {
      if (root._destroying) return
      var stdout = String(root._actionOutput || "")
      var stderr = String(root._actionError || "")
      root.finishAction(exitCode, stdout, stderr)
    }
  }
}
