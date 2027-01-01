import QtQuick
import QtQuick.Layouts
import Quickshell
import Quickshell.Io
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "Model.js" as Model
import "ServiceHost.js" as ServiceHost

Panel {
  id: root

  moduleName: "thejestersmask.steam-sd-reader"
  ipcTarget: moduleName || "thejestersmask.steam-sd-reader"
  manageIpc: false

  readonly property bool previewMode: moduleName === "preview"
  readonly property bool hasKnownUnmountedCard: Model.knownUnmountedCards(service.unmountedCandidates).length > 0

  visible: Model.barVisible(service.cards, service.unmountedCandidates, root.opened, root.previewMode)
  implicitWidth: visible ? barButton.implicitWidth : 0
  implicitHeight: visible ? barButton.implicitHeight : 0

  property string searchQuery: ""
  property int selectedIndex: 0
  property bool cursorActive: false
  property bool renaming: false
  property string renameDraft: ""

  readonly property var dummyService: QtObject {
    property var cards: []
    property var unmountedCandidates: []
    property bool steamInstalled: false
    property string steamVdfPath: ""
    property bool scanning: false
    property bool busy: false
    property string lastError: ""
    property string actionStatus: ""
    property string selectedCardUuid: ""
    property int mountedCardCount: 0
    property int totalGames: 0
    property int mountedGameCount: 0
    function setSelectedCardUuid(uuid) {}
    function scan() {}
    function mountDevice(dev) {}
    function ejectCard(uuid) {}
    function renameCard(uuid, name) {}
    function forgetCard(uuid) {}
    function linkSteamLibrary(uuid) {}
    function unlinkSteamLibrary(uuid) {}
    function launchGame(appId, name) { return false }
    function openFolder(path) {}
  }

  readonly property var hostedService: bar && bar.shell ? ServiceHost.hostedService(bar) : null
  readonly property var service: hostedService !== null ? hostedService : dummyService

  readonly property bool hideRuntimeTools: setting("hideRuntimeTools", true) !== false
  readonly property bool showBarCount: setting("showBarCount", true) !== false

  readonly property color foreground: bar ? bar.foreground : Commons.Color.foreground
  readonly property color urgent: bar ? bar.urgent : Commons.Color.urgent
  readonly property color accent: Commons.Color.accent
  readonly property color dim: Qt.darker(foreground, 1.5)
  readonly property string fontFamily: bar ? bar.fontFamily : Style.font.family

  readonly property string selectedCardUuid: service.selectedCardUuid
  readonly property var activeCard: {
    if (selectedCardUuid !== "") return Model.cardByUuid(service.cards, selectedCardUuid)
    var mounted = Model.mountedCards(service.cards)
    return mounted.length === 1 ? mounted[0] : null
  }
  readonly property var visibleGames: Model.visibleGames(
    service.cards,
    selectedCardUuid,
    searchQuery,
    hideRuntimeTools
  )
  readonly property string heroStatusText: Model.heroSubtitle(
    service.cards,
    service.unmountedCandidates,
    hideRuntimeTools,
    service.scanning,
    service.actionStatus,
    service.lastError
  )

  Binding {
    target: root.hostedService
    property: "settings"
    value: root.settings
    when: root.hostedService !== null
  }

  onOpenedChanged: {
    if (opened) {
      renaming = false
      selectedIndex = 0
      cursorActive = false
      pointerGate.reset()
      service.scan()
      Qt.callLater(function() { if (keyCatcher) keyCatcher.forceActiveFocus() })
    } else {
      renaming = false
    }
  }

  onVisibleGamesChanged: {
    if (visibleGames.length === 0) {
      selectedIndex = 0
      cursorActive = false
    } else if (selectedIndex >= visibleGames.length) {
      selectedIndex = visibleGames.length - 1
    }
  }

  function selectCard(uuid) {
    renaming = false
    service.setSelectedCardUuid(uuid)
    selectedIndex = 0
    cursorActive = false
  }

  function startRename() {
    if (!activeCard) return
    renameDraft = String(activeCard.name || "")
    renaming = true
    Qt.callLater(function() {
      if (renameField) {
        renameField.forceActiveFocus()
        renameField.selectAll()
      }
    })
  }

  function commitRename() {
    if (!activeCard) {
      renaming = false
      return
    }
    var trimmed = String(renameDraft || "").trim()
    if (trimmed !== "" && trimmed !== activeCard.name) {
      service.renameCard(activeCard.uuid, trimmed)
    }
    renaming = false
    if (keyCatcher) keyCatcher.forceActiveFocus()
  }

  function cancelRename() {
    renaming = false
    if (keyCatcher) keyCatcher.forceActiveFocus()
  }

  function moveSelection(delta) {
    if (visibleGames.length === 0) return
    pointerGate.reset()
    if (!cursorActive) {
      cursorActive = true
      selectedIndex = 0
      return
    }
    selectedIndex = Math.max(0, Math.min(visibleGames.length - 1, selectedIndex + delta))
    scrollSelectionIntoView()
  }

  function activateRow(game) {
    if (!game) return
    if (game.cardMounted && game.appId !== "") {
      if (service.launchGame(game.appId, game.name)) root.close()
    } else if (game.cardMounted && game.cardLibraryPath !== "") {
      service.openFolder(game.cardLibraryPath)
    }
  }

  function activateSelection() {
    if (!cursorActive || visibleGames.length === 0) return
    activateRow(visibleGames[selectedIndex])
  }

  function scrollSelectionIntoView() {
    if (!gameFlick || selectedIndex < 0 || selectedIndex >= gameRepeater.count) return
    var rowItem = gameRepeater.itemAt(selectedIndex)
    if (!rowItem) return
    Qt.callLater(function() {
      if (!rowItem || !gameFlick) return
      var pt = rowItem.mapToItem(gameFlick.contentItem, 0, 0)
      var margin = Style.space(6)
      var top = pt.y
      var bottom = top + rowItem.height
      var viewTop = gameFlick.contentY
      var viewBottom = viewTop + gameFlick.height
      var maxY = Math.max(0, gameFlick.contentHeight - gameFlick.height)
      if (top < viewTop + margin) gameFlick.contentY = Math.max(0, top - margin)
      else if (bottom > viewBottom - margin) gameFlick.contentY = Math.min(maxY, bottom + margin - gameFlick.height)
    })
  }

  PointerMoveGate {
    id: pointerGate
    referenceItem: gamesColumn
  }

  ShellIpc {
    target: root.ipcTarget
    function open(): void { root.open() }
    function close(): void { root.close() }
    function show(): void { root.open() }
    function hide(): void { root.close() }
    function toggle(): void { root.toggle() }
    function scan(): string { service.scan(); return "ok" }
    function launch(appId: string): string {
      return service.launchGame(appId, "") ? "ok" : "error"
    }
    function eject(uuid: string): string {
      service.ejectCard(uuid)
      return "ok"
    }
    function link(uuid: string): string {
      service.linkSteamLibrary(uuid)
      return "ok"
    }
    function unlink(uuid: string): string {
      service.unlinkSteamLibrary(uuid)
      return "ok"
    }
    function cards(): string {
      return JSON.stringify(service.cards)
    }
    function status(): string {
      return JSON.stringify({
        mountedCards: service.mountedCardCount,
        totalCards: service.cards.length,
        mountedGames: service.mountedGameCount,
        totalGames: service.totalGames,
        unmountedCandidates: service.unmountedCandidates.length,
        steamInstalled: service.steamInstalled,
        scanning: service.scanning,
        error: service.lastError
      })
    }
  }

  BarIconButton {
    id: barButton
    anchors.fill: parent
    bar: root.bar
    labelText: Model.barLabel(service.cards, root.hideRuntimeTools, root.showBarCount)
    iconComponent: Component {
      SdCardIcon {
        iconSize: barButton.iconSize
        color: service.mountedCardCount > 0
          ? root.accent
          : (root.hasKnownUnmountedCard ? root.urgent : root.barForeground)
      }
    }
    tooltipText: Model.barTooltip(
      service.cards,
      service.unmountedCandidates,
      root.hideRuntimeTools,
      service.scanning
    )
    onPressed: function(buttonCode) {
      if (buttonCode === Qt.LeftButton) root.toggle()
      else if (buttonCode === Qt.RightButton) service.scan()
    }
  }

  KeyboardPanel {
    id: panel
    anchorItem: barButton
    owner: root
    bar: root.bar
    open: root.opened
    focusTarget: keyCatcher
    contentWidth: panel.fittedContentWidth(Style.space(440))
    contentHeight: panel.fittedContentHeight(
      headerSection.implicitHeight + gamesSection.implicitHeight + Style.space(12),
      Style.space(620)
    )

    PanelKeyCatcher {
      id: keyCatcher
      anchors.fill: parent
      blocked: searchField.activeFocus || renameField.activeFocus
      onMoveRequested: function(dx, dy) {
        if (dy !== 0) root.moveSelection(dy)
      }
      onActivateRequested: root.activateSelection()
      onCloseRequested: root.close()
      onTabRequested: function(direction) { root.switchPanel(direction) }
      onTextKey: function(text) {
        if (text === "/") {
          searchField.forceActiveFocus()
        } else if (text === "r" || text === "R") {
          service.scan()
        }
      }

      ColumnLayout {
        anchors.fill: parent
        spacing: Style.space(10)

        Column {
          id: headerSection
          Layout.fillWidth: true
          spacing: Style.space(10)

          // Hero header row
          Item {
            width: parent.width
            implicitHeight: Math.max(heroIcon.implicitHeight, heroLabels.implicitHeight, rescanButton.implicitHeight)

            SdCardIcon {
              id: heroIcon
              anchors.left: parent.left
              anchors.verticalCenter: parent.verticalCenter
              iconSize: Style.font.display
              color: service.mountedCardCount > 0 ? root.accent : root.foreground
            }

            Column {
              id: heroLabels
              anchors.left: heroIcon.right
              anchors.leftMargin: Style.space(12)
              anchors.right: rescanButton.left
              anchors.rightMargin: Style.space(10)
              anchors.verticalCenter: parent.verticalCenter
              spacing: Style.space(2)

              Text {
                text: "Steam SD Reader"
                textFormat: Text.PlainText
                color: root.foreground
                font.family: root.fontFamily
                font.pixelSize: Style.font.title
                font.bold: true
              }

              Text {
                width: parent.width
                text: root.heroStatusText
                textFormat: Text.PlainText
                color: service.lastError !== "" && service.actionStatus === "" ? root.urgent : root.dim
                font.family: root.fontFamily
                font.pixelSize: Style.font.bodySmall
                elide: Text.ElideRight
              }
            }

            Button {
              id: rescanButton
              anchors.right: parent.right
              anchors.verticalCenter: parent.verticalCenter
              text: service.scanning ? "Scanning…" : "Scan"
              tooltipText: "Rescan SD cards and Steam libraries (R)"
              bordered: true
              enabled: !service.scanning
              foreground: root.foreground
              accent: root.accent
              fontFamily: root.fontFamily
              fontSize: Style.font.bodySmall
              onClicked: service.scan()
            }
          }

          PanelSeparator {
            foreground: root.foreground
          }

          // Unmounted removable drive banner (one-click mount)
          Repeater {
            model: service.unmountedCandidates

            delegate: BorderSurface {
              required property var modelData
              width: headerSection.width
              implicitHeight: unmountedRow.implicitHeight + Style.space(12)
              radius: Style.cornerRadius
              color: Style.hoverFillFor(root.foreground, root.accent)
              borderSpec: Border.controlSpec("normal", root.foreground, root.accent)

              RowLayout {
                id: unmountedRow
                anchors.fill: parent
                anchors.margins: Style.space(6)
                spacing: Style.space(8)

                Column {
                  Layout.fillWidth: true
                  spacing: Style.space(2)

                  Text {
                    width: parent.width
                    text: (modelData.knownCard ? "Known SD card unmounted: " : "Unmounted removable drive: ") + String(modelData.label || modelData.name)
                    textFormat: Text.PlainText
                    color: root.foreground
                    font.family: root.fontFamily
                    font.pixelSize: Style.font.bodySmall
                    font.bold: true
                    elide: Text.ElideRight
                  }

                  Text {
                    width: parent.width
                    text: String(modelData.device) + " · " + String(modelData.fstype || "unknown") + (modelData.sizeBytes > 0 ? " · " + Model.formatBytes(modelData.sizeBytes) : "")
                    textFormat: Text.PlainText
                    color: root.dim
                    font.family: root.fontFamily
                    font.pixelSize: Style.font.caption
                    elide: Text.ElideRight
                  }
                }

                Button {
                  text: "Mount"
                  bordered: true
                  enabled: !service.busy
                  foreground: root.foreground
                  accent: root.accent
                  fontFamily: root.fontFamily
                  fontSize: Style.font.bodySmall
                  onClicked: service.mountDevice(modelData.device)
                }
              }
            }
          }

          // Search box
          RowLayout {
            width: parent.width
            spacing: Style.space(6)

            TextField {
              id: searchField
              Layout.fillWidth: true
              placeholderText: "Search games or SD cards… (/)"
              text: root.searchQuery
              foreground: root.foreground
              accent: root.accent
              onTextEdited: {
                root.searchQuery = text
                root.selectedIndex = 0
              }
              Keys.onEscapePressed: {
                if (text !== "") {
                  text = ""
                  root.searchQuery = ""
                } else {
                  keyCatcher.forceActiveFocus()
                }
              }
              Keys.onDownPressed: {
                keyCatcher.forceActiveFocus()
                root.moveSelection(1)
              }
              Keys.onReturnPressed: {
                if (root.visibleGames.length > 0) root.activateRow(root.visibleGames[0])
              }
            }

            Button {
              visible: root.searchQuery !== ""
              text: "Clear"
              bordered: true
              foreground: root.foreground
              accent: root.accent
              fontFamily: root.fontFamily
              fontSize: Style.font.bodySmall
              onClicked: {
                root.searchQuery = ""
                searchField.text = ""
              }
            }
          }

          // Card filter tabs
          Flickable {
            visible: service.cards.length > 0
            width: parent.width
            height: cardTabsRow.implicitHeight
            contentWidth: cardTabsRow.implicitWidth
            contentHeight: cardTabsRow.implicitHeight
            clip: true
            flickableDirection: Flickable.HorizontalFlick

            Row {
              id: cardTabsRow
              spacing: Style.space(6)

              Button {
                text: "All (" + service.totalGames + ")"
                selected: root.selectedCardUuid === ""
                bordered: true
                foreground: root.foreground
                accent: root.accent
                fontFamily: root.fontFamily
                fontSize: Style.font.bodySmall
                onClicked: root.selectCard("")
              }

              Repeater {
                model: service.cards

                delegate: Button {
                  required property var modelData
                  readonly property int count: Model.filterCardGames(modelData, root.hideRuntimeTools).length
                  text: (modelData.mounted ? "● " : "○ ") + String(modelData.name) + " (" + count + ")"
                  selected: root.selectedCardUuid === String(modelData.uuid)
                  bordered: true
                  foreground: modelData.mounted ? root.foreground : root.dim
                  accent: root.accent
                  fontFamily: root.fontFamily
                  fontSize: Style.font.bodySmall
                  onClicked: root.selectCard(modelData.uuid)
                }
              }
            }
          }

          // Active card controls bar (rename, link/unlink Steam, open folder, eject/forget)
          BorderSurface {
            visible: root.activeCard !== null
            width: parent.width
            implicitHeight: cardMetaCol.implicitHeight + Style.space(12)
            radius: Style.cornerRadius
            color: Style.selectedFillFor(root.foreground, root.accent)
            borderSpec: Border.controlSpec("normal", root.foreground, root.accent)

            Column {
              id: cardMetaCol
              anchors.fill: parent
              anchors.margins: Style.space(6)
              spacing: Style.space(6)

              RowLayout {
                visible: !root.renaming
                width: parent.width
                spacing: Style.space(6)

                Column {
                  Layout.fillWidth: true
                  spacing: Style.space(2)

                  Text {
                    width: parent.width
                    text: root.activeCard ? String(root.activeCard.name) : ""
                    textFormat: Text.PlainText
                    color: root.foreground
                    font.family: root.fontFamily
                    font.pixelSize: Style.font.body
                    font.bold: true
                    elide: Text.ElideRight
                  }

                  Text {
                    width: parent.width
                    text: {
                      if (!root.activeCard) return ""
                      var parts = []
                      parts.push(root.activeCard.mounted ? "Mounted" : "Offline")
                      if (root.activeCard.freeBytes > 0 && root.activeCard.totalBytes > 0) {
                        parts.push(Model.formatBytes(root.activeCard.freeBytes) + " free / " + Model.formatBytes(root.activeCard.totalBytes))
                      } else if (root.activeCard.totalBytes > 0) {
                        parts.push(Model.formatBytes(root.activeCard.totalBytes))
                      }
                      if (root.activeCard.mounted && root.activeCard.steamLinked) {
                        parts.push("Linked in Steam")
                      }
                      return parts.join(" · ")
                    }
                    textFormat: Text.PlainText
                    color: root.dim
                    font.family: root.fontFamily
                    font.pixelSize: Style.font.caption
                    elide: Text.ElideRight
                  }
                }

                Button {
                  text: "Rename"
                  bordered: true
                  enabled: !service.busy
                  foreground: root.foreground
                  accent: root.accent
                  fontFamily: root.fontFamily
                  fontSize: Style.font.caption
                  onClicked: root.startRename()
                }
              }

              // Inline rename editor
              RowLayout {
                visible: root.renaming
                width: parent.width
                spacing: Style.space(6)

                TextField {
                  id: renameField
                  Layout.fillWidth: true
                  text: root.renameDraft
                  placeholderText: "Card name"
                  foreground: root.foreground
                  accent: root.accent
                  onTextEdited: root.renameDraft = text
                  Keys.onReturnPressed: root.commitRename()
                  Keys.onEscapePressed: root.cancelRename()
                }

                Button {
                  text: "Save"
                  bordered: true
                  foreground: root.foreground
                  accent: root.accent
                  fontFamily: root.fontFamily
                  fontSize: Style.font.caption
                  onClicked: root.commitRename()
                }

                Button {
                  text: "Cancel"
                  bordered: true
                  foreground: root.dim
                  accent: root.accent
                  fontFamily: root.fontFamily
                  fontSize: Style.font.caption
                  onClicked: root.cancelRename()
                }
              }

              // Action buttons row
              Flow {
                width: parent.width
                spacing: Style.space(6)

                Button {
                  visible: root.activeCard !== null && root.activeCard.mounted && service.steamInstalled
                  text: root.activeCard && root.activeCard.steamLinked ? "Unlink Steam" : "Link to Steam"
                  tooltipText: root.activeCard && root.activeCard.steamLinked
                    ? "Remove this SD card from Steam's libraryfolders.vdf"
                    : "Register this SD card in Steam's libraryfolders.vdf"
                  bordered: true
                  selected: root.activeCard !== null && root.activeCard.steamLinked
                  enabled: !service.busy
                  foreground: root.foreground
                  accent: root.accent
                  fontFamily: root.fontFamily
                  fontSize: Style.font.caption
                  onClicked: {
                    if (!root.activeCard) return
                    if (root.activeCard.steamLinked) service.unlinkSteamLibrary(root.activeCard.uuid)
                    else service.linkSteamLibrary(root.activeCard.uuid)
                  }
                }

                Button {
                  visible: root.activeCard !== null && root.activeCard.mounted && root.activeCard.mountpoint !== ""
                  text: "Open Folder"
                  bordered: true
                  foreground: root.foreground
                  accent: root.accent
                  fontFamily: root.fontFamily
                  fontSize: Style.font.caption
                  onClicked: if (root.activeCard) service.openFolder(root.activeCard.mountpoint)
                }

                Button {
                  visible: root.activeCard !== null && root.activeCard.mounted
                  text: "Eject"
                  tooltipText: "Safely unmount SD card via udisksctl"
                  bordered: true
                  enabled: !service.busy
                  foreground: root.urgent
                  accent: root.urgent
                  fontFamily: root.fontFamily
                  fontSize: Style.font.caption
                  onClicked: if (root.activeCard) service.ejectCard(root.activeCard.uuid)
                }

                Button {
                  visible: root.activeCard !== null && !root.activeCard.mounted
                  text: "Forget Card"
                  tooltipText: "Remove this offline SD card from your saved catalog"
                  bordered: true
                  enabled: !service.busy
                  foreground: root.urgent
                  accent: root.urgent
                  fontFamily: root.fontFamily
                  fontSize: Style.font.caption
                  onClicked: if (root.activeCard) service.forgetCard(root.activeCard.uuid)
                }
              }
            }
          }
        }

        // Scrollable games section
        Item {
          id: gamesSection
          Layout.fillWidth: true
          Layout.fillHeight: true
          implicitHeight: root.visibleGames.length === 0
            ? emptyState.implicitHeight + Style.space(16)
            : Math.min(gamesColumn.implicitHeight, Style.space(340))

          Column {
            id: emptyState
            visible: root.visibleGames.length === 0
            anchors.centerIn: parent
            width: parent.width - Style.space(16)
            spacing: Style.space(6)

            Text {
              width: parent.width
              horizontalAlignment: Text.AlignHCenter
              text: root.searchQuery !== ""
                ? "No games match \"" + root.searchQuery + "\""
                : (service.cards.length === 0
                  ? "Insert a Steam SD card to start cataloging games."
                  : "No Steam games found on this card.")
              textFormat: Text.PlainText
              color: root.dim
              font.family: root.fontFamily
              font.pixelSize: Style.font.body
              wrapMode: Text.WordWrap
            }

            Text {
              visible: service.cards.length === 0 && root.searchQuery === ""
              width: parent.width
              horizontalAlignment: Text.AlignHCenter
              text: "Supports Steam Deck (steamapps/) and desktop (SteamLibrary/steamapps/) cards over built-in SD slots or USB readers."
              textFormat: Text.PlainText
              color: root.dim
              font.family: root.fontFamily
              font.pixelSize: Style.font.caption
              wrapMode: Text.WordWrap
            }
          }

          Flickable {
            id: gameFlick
            visible: root.visibleGames.length > 0
            anchors.fill: parent
            contentWidth: width
            contentHeight: gamesColumn.implicitHeight
            clip: true
            boundsBehavior: Flickable.StopAtBounds

            WheelScroll {
              flickable: gameFlick
              gate: pointerGate
            }

            Column {
              id: gamesColumn
              width: gameFlick.width
              spacing: Style.space(4)

              Repeater {
                id: gameRepeater
                model: root.visibleGames

                delegate: CursorSurface {
                  id: gameRow
                  required property var modelData
                  required property int index

                  width: gamesColumn.width
                  implicitHeight: rowLayout.implicitHeight + Style.space(12)
                  hasCursor: root.cursorActive && root.selectedIndex === index
                  foreground: root.foreground
                  accent: root.accent

                  MouseArea {
                    anchors.fill: parent
                    hoverEnabled: true
                    cursorShape: modelData.cardMounted ? Qt.PointingHandCursor : Qt.ArrowCursor
                    onPositionChanged: function(mouse) {
                      if (pointerGate.moved(gameRow, mouse)) {
                        root.cursorActive = true
                        root.selectedIndex = index
                      }
                    }
                    onClicked: root.activateRow(modelData)
                  }

                  RowLayout {
                    id: rowLayout
                    anchors.fill: parent
                    anchors.leftMargin: Style.space(8)
                    anchors.rightMargin: Style.space(8)
                    anchors.topMargin: Style.space(6)
                    anchors.bottomMargin: Style.space(6)
                    spacing: Style.space(8)

                    Column {
                      Layout.fillWidth: true
                      spacing: Style.space(2)

                      Text {
                        width: parent.width
                        text: modelData.name
                        textFormat: Text.PlainText
                        color: modelData.cardMounted ? root.foreground : root.dim
                        font.family: root.fontFamily
                        font.pixelSize: Style.font.body
                        font.bold: modelData.cardMounted
                        elide: Text.ElideRight
                      }

                      Text {
                        width: parent.width
                        text: {
                          var parts = []
                          if (root.selectedCardUuid === "") parts.push(modelData.cardName)
                          parts.push(modelData.cardMounted ? "Mounted" : "Offline")
                          if (modelData.sizeBytes > 0) parts.push(Model.formatBytes(modelData.sizeBytes))
                          return parts.join(" · ")
                        }
                        textFormat: Text.PlainText
                        color: root.dim
                        font.family: root.fontFamily
                        font.pixelSize: Style.font.caption
                        elide: Text.ElideRight
                      }
                    }

                    Text {
                      visible: modelData.cardMounted && modelData.appId !== ""
                      text: "Play ▶"
                      textFormat: Text.PlainText
                      color: root.accent
                      font.family: root.fontFamily
                      font.pixelSize: Style.font.caption
                      font.bold: true
                    }

                    Text {
                      visible: !modelData.cardMounted
                      text: "Insert card"
                      textFormat: Text.PlainText
                      color: root.dim
                      font.family: root.fontFamily
                      font.pixelSize: Style.font.caption
                    }
                  }
                }
              }
            }
          }
        }
      }
    }
  }
}
