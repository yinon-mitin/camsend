import QtQuick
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
  property int newClips: 0
  property int unfinished: 0
  property bool popupOpen: false

  readonly property bool active: job !== null && ["connecting", "copying", "converting"].indexOf(job.phase) >= 0
  readonly property bool waiting: active && job.waiting === true
  readonly property string script: Qt.resolvedUrl("camsend").toString().replace("file://", "")

  implicitWidth: button.implicitWidth
  implicitHeight: button.implicitHeight

  // Only the settings present in shell.json; camsend holds the defaults.
  function command(verb) {
    var args = [root.script]
    var names = { host: "host", destination: "dest", forgeff: "forgeff", quality: "quality",
                  source: "source", keepConnection: "keep", fetchTo: "fetch-to" }
    for (var name in names) {
      var value = root.setting(name, "")
      if (value !== "") args.push("--" + names[name] + "=" + value)
    }
    args.push(verb)
    return args
  }

  function refresh() { if (!statusProcess.running) statusProcess.running = true }
  function act(verb) {
    Quickshell.execDetached(root.command(verb))
    soon.restart()
  }
  function close() { popupOpen = false }
  function toggle() {
    popupOpen = !popupOpen
    if (popupOpen) refresh()
  }

  // omarchy-shell yinon.camsend toggle|pick
  IpcHandler {
    target: "yinon.camsend"
    function toggle(): void { root.toggle() }
    function pick(): void { root.act("pick") }
  }

  function headline() {
    if (!job) return ""
    if (waiting) return strings.t("phase.waiting")
    return job.phase === "error" ? strings.t("error." + job.error) : strings.t("phase." + job.phase)
  }

  function summary() {
    if (!card) return strings.t("card.none")
    return strings.t("card.summary")
      .arg(strings.tn("card.clips", card.clips).arg(Commons.I18n.formatNumber(card.clips)))
      .arg(Commons.I18n.formatNumber(card.bytes / 1e9, 1))
      .arg(Commons.I18n.formatNumber(newClips))
  }

  function details() {
    if (!job) return ""
    var lines = []
    if (job.total > 0) {
      if (job.phase === "copying")
        lines.push(strings.t("progress.sent").arg(job.sent).arg(job.total).arg(job.copy_percent))
      lines.push(strings.t("progress.converted").arg(job.converted).arg(job.total))
    }
    if (job.to_fetch) lines.push(strings.t("progress.fetched").arg(job.fetched).arg(job.to_fetch))
    if (job.current) lines.push(strings.t("progress.current").arg(job.current.name).arg(job.current.percent))
    if (job.failed && job.failed.length) lines.push(strings.t("progress.failed").arg(job.failed.join(", ")))
    if (job.kept) lines.push(strings.t("progress.kept").arg(job.kept))
    if (job.skipped) lines.push(strings.t("progress.skipped").arg(job.skipped))
    if (job.phase === "error" && job.detail) lines.push(job.detail)
    return lines.join("\n")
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
          root.newClips = snapshot.new || 0
          root.unfinished = snapshot.unfinished || 0
        } catch (error) {
          console.warn("camsend: unreadable status")
        }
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
  Timer { interval: 1500; repeat: true; running: root.active || root.popupOpen; onTriggered: root.refresh() }
  Component.onCompleted: root.refresh()

  WidgetButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    text: !root.active ? "\u{F0ED2}" : (root.job.total > 0 ? "\u{F0ED2} " + root.job.converted + "/" + root.job.total : "\u{F0ED2} …")
    active: root.waiting || (root.job !== null && root.job.phase === "error")
    tooltipText: strings.t("tooltip")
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

  PopupCard {
    id: popup
    anchorItem: root
    bar: root.bar
    owner: root
    open: root.popupOpen
    contentWidth: popup.fittedContentWidth(Style.space(340))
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
      PlainLine { text: root.summary() }
      PlainLine { text: root.headline(); visible: text !== "" }
      PlainLine { text: root.details(); visible: text !== "" }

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
          visible: !root.active
          text: strings.t("button.pick")
          onClicked: { root.close(); root.act("pick") }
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
