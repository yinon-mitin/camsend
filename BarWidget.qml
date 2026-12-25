import QtQuick
import QtQuick.Controls as Controls
import Quickshell
import Quickshell.Io
import qs.Commons
import qs.Commons as Commons
import qs.Ui

// Always on the bar: the Mac mini converts chosen files as well as a camera card.
// All the work happens in the `camsend` script beside this file, which keeps
// running when the shell reloads.
BarWidget {
  id: root
  moduleName: "yinon.camsend"

  property var card: null
  property var job: null
  property var target: null
  property int newClips: 0
  property int unfinished: 0
  property bool popupOpen: false
  property real now: Date.now() / 1000

  readonly property var files: job && job.files ? job.files : []
  readonly property var progress: job && job.progress ? job.progress : ({ sent: 0, converted: 0, received: 0, overall: 0 })
  // The file being worked on, for the list to follow: encoding before copying.
  readonly property int currentFile: {
    var states = ["receiving", "converting", "sending"]
    for (var i = 0; i < states.length; i++)
      for (var j = 0; j < files.length; j++)
        if (files[j].state === states[i]) return j
    return -1
  }

  readonly property bool active: job !== null && ["connecting", "copying", "converting"].indexOf(job.phase) >= 0
  readonly property bool waiting: active && job.waiting === true
  readonly property string script: Qt.resolvedUrl("camsend").toString().replace("file://", "")

  implicitWidth: button.implicitWidth
  implicitHeight: button.implicitHeight

  // camsend reads the settings in shell.json itself, so a terminal sees the same ones.
  function command(verb) { return [root.script, verb] }

  function saveTarget(folder) {
    if (folder.charAt(0) !== "/") return
    var entry = { id: root.moduleName }
    for (var key in root.settings) if (key !== "id") entry[key] = root.settings[key]
    entry.fetchTo = folder
    root.settings = entry
    if (root.bar && root.bar.shell && typeof root.bar.shell.updateEntryInline === "function")
      root.bar.shell.updateEntryInline(root.moduleName, entry)
    soon.restart()
  }
  function targetLine() {
    if (!target) return ""
    return strings.t(target.offline ? "target.offline" : "target").arg(target.path.replace(/^\/home\/[^\/]+/, "~")).arg(size(target.free))
  }

  function refresh() { if (!statusProcess.running) statusProcess.running = true }
  function act(verb) {
    Quickshell.execDetached(root.command(verb))
    soon.restart()
  }
  // {"files": [absolute paths]}, from the file manager's menu.
  function convert(request) {
    var files = null
    try { files = JSON.parse(request).files } catch (error) { }
    if (!Array.isArray(files)) {
      console.warn("camsend: convert needs {\"files\": [...]}")
      return
    }
    files = files.filter(function(path) { return typeof path === "string" && path.charAt(0) === "/" })
    if (!files.length) return
    Quickshell.execDetached(root.command("start").concat(files))
    soon.restart()
    popupOpen = true
  }
  function close() { popupOpen = false }
  function toggle() {
    popupOpen = !popupOpen
    if (popupOpen) refresh()
  }

  // omarchy-shell yinon.camsend toggle|pick|convert '{"files": ["/a.mp4"]}'|saveTo /folder
  IpcHandler {
    target: "yinon.camsend"
    function toggle(): void { root.toggle() }
    function pick(): void { root.act("pick") }
    function convert(request: string): void { root.convert(request) }
    function saveTo(folder: string): void { root.saveTarget(folder) }
  }

  function headline() {
    if (!job) return ""
    if (waiting) return strings.t("phase.waiting")
    if (active && job.making_room === true) return strings.t("phase.making-room")
    if (job.phase === "done" && !job.total && !job.fetched) return strings.t("phase.nothing")
    return job.phase === "error" ? strings.t("error." + job.error) : strings.t("phase." + job.phase)
  }

  function summary() {
    if (!card) return job ? "" : strings.t("hint")
    return strings.t("card.summary")
      .arg(strings.tn("card.clips", card.clips).arg(Commons.I18n.formatNumber(card.clips)))
      .arg(Commons.I18n.formatNumber(card.bytes / 1e9, 1))
      .arg(Commons.I18n.formatNumber(newClips))
  }

  // What went wrong or was left out; empty when all is well.
  function troubles() {
    if (!job) return ""
    var lines = []
    if (job.failed && job.failed.length) lines.push(strings.t("progress.failed").arg(job.failed.join(", ")))
    if (job.kept) lines.push(strings.t("progress.kept").arg(job.kept))
    if (job.skipped) lines.push(strings.t("progress.skipped").arg(job.skipped))
    if (job.phase === "error" && job.detail) lines.push(job.detail)
    return lines.join("\n")
  }

  function size(bytes) {
    return bytes >= 1e9 ? strings.t("size.gb").arg(Commons.I18n.formatNumber(bytes / 1e9, 1))
                        : strings.t("size.mb").arg(Commons.I18n.formatNumber(bytes / 1e6, bytes < 1e7 ? 1 : 0))
  }
  function clock(seconds) {
    var s = Math.max(0, Math.round(seconds)), pad = function(n) { return (n < 10 ? "0" : "") + n }
    var h = Math.floor(s / 3600), m = Math.floor(s / 60) % 60
    return h > 0 ? h + ":" + pad(m) + ":" + pad(s % 60) : m + ":" + pad(s % 60)
  }
  function percent(share) { return Math.floor(share * 100) + "%" }

  function timing() {
    if (!job || !job.started_at) return ""
    var parts = [strings.t("time.elapsed").arg(clock((job.finished_at || now) - job.started_at))]
    if (active && job.eta) parts.push(strings.t("time.left").arg(clock(job.eta)))
    return parts.join("  ·  ")
  }

  // Sizes before and after, for the files that already have a result.
  function saving() {
    var before = 0, after = 0
    for (var i = 0; i < files.length; i++) {
      if (!files[i].output_size || !files[i].size) continue
      before += files[i].size
      after += files[i].output_size
    }
    if (!before) return ""
    var change = Math.round((after / before - 1) * 100)
    return strings.t("size.saving").arg(size(before)).arg(size(after)).arg((change > 0 ? "+" : change < 0 ? "\u2212" : "") + Math.abs(change))
  }

  function countAndSpeed(done, total, speed) {
    var text = done + "/" + total
    return speed ? text + "  ·  " + speed : text
  }
  // Live while a file is on its way, the average once it is over.
  function transfer(way) {
    var speed = job && job.speeds ? job.speeds[way] : 0
    if (!speed) return ""
    var live = active && files.some(function(file) { return file.state === way })
    return strings.t(live ? "speed" : "speed.average").arg(size(speed))
  }

  function fileResult(file) {
    if (["sending", "converting", "receiving"].indexOf(file.state) >= 0)
      return strings.t("state." + file.state) + " " + file.percent + "%"
    if (file.output_size) return size(file.size) + " → " + size(file.output_size)
    return strings.t("state." + file.state)
  }
  function fileIcon(state) {
    return ({ sending: "\u{F0552}", receiving: "\u{F01DA}", converting: "\u{F0493}", converted: "\u{F012C}",
              received: "\u{F012C}", failed: "\u{F0156}" })[state] || "\u{F0150}"
  }

  Commons.Translations { id: strings; directory: Qt.resolvedUrl("i18n") }

  Process {
    id: statusProcess
    command: root.command("status")
    stdout: StdioCollector {
      onStreamFinished: {
        try {
          var snapshot = JSON.parse(text)
          root.card = snapshot.card
          root.job = snapshot.job
          root.target = snapshot.target || null
          root.newClips = snapshot.new || 0
          root.unfinished = snapshot.unfinished || 0
          root.now = Date.now() / 1000
        } catch (error) {
          console.warn("camsend: unreadable status")
        }
      }
    }
  }

  Process {
    id: targetPicker
    command: root.command("pick-target")
    stdout: StdioCollector {
      onStreamFinished: {
        root.saveTarget(text.replace(/\n$/, ""))
        root.popupOpen = true
      }
    }
  }

  // Blocks until something is mounted or unmounted, so idling costs nothing.
  Process {
    running: true
    command: ["findmnt", "--poll=mount,umount", "--noheadings", "--output", "ACTION,TARGET"]
    stdout: SplitParser { onRead: soon.restart() }
  }

  Timer { id: soon; interval: 700; onTriggered: root.refresh() }
  Timer { interval: root.active && root.popupOpen ? 700 : 1500; repeat: true; running: root.active || root.popupOpen; onTriggered: root.refresh() }
  Component.onCompleted: root.refresh()

  WidgetButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    text: !root.active ? "\u{F0567}" : (root.files.length > 0 ? "\u{F0567} " + root.percent(root.progress.overall) : "\u{F0567} …")
    active: root.waiting || (root.job !== null && root.job.phase === "error")
    tooltipText: root.active && root.job.eta ? strings.t("tooltip") + "\n" + root.timing() : strings.t("tooltip")
    onPressed: function(mouseButton) { root.toggle() }
  }

  component PlainLine: Text {
    textFormat: Text.PlainText
    width: parent ? parent.width : implicitWidth
    wrapMode: Text.Wrap
    color: Commons.Color.popups.text
    font.family: Style.font.family
    font.pixelSize: Style.font.body
  }

  component Bar: Rectangle {
    id: track
    property real value: 0
    property color fill: Commons.Color.accent
    width: parent ? parent.width : 0
    height: Style.space(6)
    radius: height / 2
    color: Util.alpha(Commons.Color.popups.text, 0.15)
    Rectangle {
      width: parent.width * Math.max(0, Math.min(1, track.value))
      height: parent.height
      radius: parent.radius
      color: track.fill
      Behavior on width { NumberAnimation { duration: Style.duration(250); easing.type: Easing.OutCubic } }
    }
  }

  // One stage of the job: its name, how much of it is done, and a bar.
  component Stage: Column {
    id: stage
    property string label: ""
    property string info: ""
    property real value: 0
    width: parent ? parent.width : 0
    spacing: Style.space(4)
    Item {
      width: parent.width
      height: stageLabel.implicitHeight
      PlainLine { id: stageLabel; width: implicitWidth; text: stage.label }
      PlainLine {
        anchors.right: parent.right
        width: implicitWidth
        text: stage.info
        opacity: 0.7
      }
    }
    Bar { value: stage.value }
  }

  PopupCard {
    id: popup
    anchorItem: root
    bar: root.bar
    owner: root
    open: root.popupOpen
    contentWidth: popup.fittedContentWidth(Style.space(420))
    contentHeight: popup.fittedContentHeight(column.implicitHeight)

    Column {
      id: column
      width: parent.width
      spacing: Style.space(8)

      PlainLine {
        text: strings.t("title")
        font.pixelSize: Style.font.subtitle
        font.bold: true
      }
      PlainLine { text: root.summary(); visible: text !== "" }
      PlainLine { text: root.headline(); visible: text !== "" }

      Column {
        width: parent.width
        spacing: Style.space(10)
        visible: root.files.length > 0

        Item {
          width: parent.width
          height: overall.implicitHeight
          PlainLine {
            id: overall
            width: implicitWidth
            text: root.percent(root.progress.overall)
            font.pixelSize: Style.font.subtitle * 1.5
            font.bold: true
          }
          PlainLine {
            anchors.right: parent.right
            anchors.baseline: overall.baseline
            width: implicitWidth
            text: root.timing()
            opacity: 0.7
          }
        }

        Stage {
          label: strings.t("stage.sent")
          value: root.progress.sent
          info: root.job ? root.countAndSpeed(root.job.sent, root.job.total, root.transfer("sending")) : ""
          visible: root.job !== null && root.job.total > 0
        }
        Stage {
          label: strings.t("stage.converted")
          value: root.progress.converted
          info: root.job ? root.countAndSpeed(root.job.converted, root.job.total,
                                              root.job.speed ? strings.t("speed.encoding").arg(Commons.I18n.formatNumber(root.job.speed, 1)) : "") : ""
          visible: root.job !== null && root.job.total > 0
        }
        Stage {
          label: strings.t("stage.received")
          value: root.progress.received
          info: root.job ? root.countAndSpeed(root.job.fetched, root.job.to_fetch, root.transfer("receiving")) : ""
          visible: root.job !== null && root.job.folder !== "" && root.job.to_fetch > 0
        }

        PanelSeparator { foreground: Commons.Color.popups.text }

        ListView {
          id: list
          width: parent.width
          height: Math.min(contentHeight, Style.spacing.popupRowHeight * 7)
          clip: true
          interactive: contentHeight > height
          boundsBehavior: Flickable.StopAtBounds
          // A number, not the array: a new array every poll would reset the scrolling.
          model: root.files.length
          readonly property int follow: root.currentFile
          onFollowChanged: if (follow >= 0 && !listHover.hovered) positionViewAtIndex(follow, ListView.Center)
          HoverHandler { id: listHover }
          WheelScroll { flickable: list }
          Controls.ScrollBar.vertical: Controls.ScrollBar { policy: Controls.ScrollBar.AsNeeded }

          delegate: Item {
            id: row
            required property int index
            readonly property var file: root.files[index] || ({ name: "", state: "waiting", percent: 0, size: 0, output_size: 0 })
            readonly property bool busy: ["sending", "converting", "receiving"].indexOf(file.state) >= 0
            width: ListView.view.width - Style.space(10)
            height: Style.spacing.popupRowHeight
            opacity: file.state === "waiting" || file.state === "queued" ? 0.6 : 1

            PlainLine {
              id: glyph
              anchors.verticalCenter: parent.verticalCenter
              width: Style.space(22)
              text: root.fileIcon(row.file.state)
              color: row.file.state === "failed" ? Commons.Color.urgent
                : row.busy || row.file.state === "received" ? Commons.Color.accent : Commons.Color.popups.text
            }
            PlainLine {
              anchors.left: glyph.right
              anchors.right: result.left
              anchors.rightMargin: Style.space(10)
              anchors.verticalCenter: parent.verticalCenter
              text: row.file.name
              wrapMode: Text.NoWrap
              elide: Text.ElideMiddle
            }
            PlainLine {
              id: result
              anchors.right: parent.right
              anchors.verticalCenter: parent.verticalCenter
              width: implicitWidth
              wrapMode: Text.NoWrap
              text: root.fileResult(row.file)
              opacity: 0.7
            }
            Bar {
              anchors.bottom: parent.bottom
              visible: row.busy
              height: Style.space(2)
              value: row.file.percent / 100
            }
          }
        }

        PlainLine { text: root.saving(); visible: text !== "" }
      }

      PlainLine {
        text: root.troubles()
        visible: text !== ""
        color: root.job && (root.job.phase === "error" || (root.job.failed && root.job.failed.length))
          ? Commons.Color.urgent : Commons.Color.popups.text
      }

      PlainLine {
        text: root.targetLine()
        visible: text !== ""
        wrapMode: Text.Wrap
        color: root.target && root.target.offline ? Commons.Color.urgent : Commons.Color.popups.text
        opacity: 0.7
      }

      PlainLine { text: strings.t("unfinished").arg(root.unfinished); visible: !root.active && root.unfinished > 0 }

      Flow {
        width: parent.width
        spacing: Style.space(8)
        Button {
          bordered: true
          visible: root.waiting
          text: strings.t("button.connect")
          onClicked: root.act("connect")
        }
        Button {
          bordered: true
          visible: root.job !== null && !!root.job.folder && (root.job.fetched > 0 || (!!root.job.already && root.job.already.length > 0))
          text: strings.t("button.folder")
          onClicked: { root.close(); Quickshell.execDetached(["xdg-open", root.job.folder]) }
        }
        Button {
          bordered: true
          visible: !root.active
          text: strings.t("button.pick")
          onClicked: { root.close(); root.act("pick") }
        }
        Button {
          bordered: true
          visible: !root.active
          text: strings.t("button.pick-folder")
          onClicked: { root.close(); root.act("pick-folder") }
        }
        Button {
          bordered: true
          visible: !root.active
          text: strings.t("button.pick-target")
          onClicked: { root.close(); targetPicker.running = true }
        }
        Button {
          bordered: true
          visible: !root.active && root.job !== null && !!root.job.already && root.job.already.length > 0
          text: strings.t("button.again")
          onClicked: root.act("again")
        }
        Button {
          bordered: true
          visible: !root.active && root.card === null && root.unfinished > 0
          text: strings.t("button.resume")
          onClicked: root.act("start")
        }
        Button {
          bordered: true
          visible: !root.active && root.card !== null
          text: strings.t("button.start")
          onClicked: root.act("start")
        }
        Button {
          bordered: true
          visible: root.active
          text: strings.t("button.cancel")
          onClicked: root.act("cancel")
        }
        Button {
          bordered: true
          visible: !root.active && root.job !== null
          text: strings.t("button.dismiss")
          onClicked: root.act("dismiss")
        }
      }
    }
  }
}
