import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material
import QtQuick.Layouts
import QtQuick.Window

ApplicationWindow {
    id: hudWindow
    visible: false
    width: 920
    height: 720
    minimumWidth: 460
    minimumHeight: 480
    title: "JARVIS X"
    color: "#070e18"
    font.family: "Segoe UI Variable"
    Material.theme: Material.Dark
    Material.accent: "#60efda"
    Material.background: "#101e2b"

    property bool expanded: false
    property bool showRoutes: false
    property bool showSystem: false
    property bool animationsEnabled: true
    property alias logVoiceTranscript: routeTranscriptLogging.checked
    property int metricIntervalIndex: 1
    onMetricIntervalIndexChanged: systemMetrics.setInterval([1000, 2000, 5000, 10000][metricIntervalIndex])
    property var routes: []
    Connections {
        target: dashboard
        function onPlanChanged() {
            if (hudWindow.showRoutes)
                hudWindow.routes = dashboard.recentVoiceRoutes()
        }
    }
    readonly property bool monitorVisible: expanded && showSystem && visible && visibility !== Window.Minimized
    onMonitorVisibleChanged: systemMetrics.setEnabled(monitorVisible)

    component MetricRow: ColumnLayout {
        id: metric
        required property string title
        required property string reading
        property var history: []
        spacing: 4
        Label { text: metric.title; color: "#68e5d7"; font.bold: true }
        Label {
            Layout.fillWidth: true
            text: metric.reading
            color: "#eaf8ff"
            wrapMode: Text.Wrap
        }
        Canvas {
            id: graph
            visible: metric.history.length > 0
            Layout.fillWidth: true
            Layout.preferredHeight: 28
            property var points: metric.history
            onPointsChanged: requestPaint()
            onWidthChanged: requestPaint()
            onPaint: {
                const ctx = getContext("2d")
                ctx.clearRect(0, 0, width, height)
                ctx.fillStyle = "#132b38"
                ctx.fillRect(0, 0, width, height)
                ctx.fillStyle = "#60dfd0"
                for (let i = 0; i < points.length; ++i) {
                    if (points[i] === null || points[i] === undefined)
                        continue
                    const h = Math.min(points[i], 100) * height / 100
                    ctx.fillRect(i * width / 30, height - h, Math.max(1, width / 30 - 2), h)
                }
            }
        }
    }

    function reading(value, suffix, digits) {
        return value === undefined || value === null ? "Н/Д" : Number(value).toFixed(digits) + suffix
    }

    component HudScrollBar: ScrollBar {
        policy: ScrollBar.AlwaysOn
        visible: size < 1
        padding: 1
        contentItem: Rectangle {
            implicitWidth: 6
            radius: 3
            color: "#426476"
        }
    }

    component HudButton: Button {
        id: control
        property bool primary: false
        hoverEnabled: true
        leftPadding: 16
        rightPadding: 16
        topPadding: 10
        bottomPadding: 10
        font.pixelSize: 14
        font.weight: Font.DemiBold
        contentItem: Text {
            text: control.text
            color: !control.enabled ? "#7490a0" : control.primary ? "#092326" : "#e0f6ff"
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
            font: control.font
        }
        background: Rectangle {
            radius: 11
            color: !control.enabled ? "#13212e" : control.primary
                ? (control.hovered ? "#a0fff0" : "#64e8d5")
                : (control.hovered ? "#203748" : "#132633")
            border.color: control.activeFocus ? "#91fff0" : control.primary ? "#64e8d5" : "#2b4959"
        }
    }

    Dialog {
        id: freeTierDialog
        objectName: "freeTierDialog"
        anchors.centerIn: parent
        title: "Продление Free Tier"
        modal: true
        standardButtons: Dialog.Ok | Dialog.Cancel
        onOpened: {
            freeVerified.checked = false
            standardButton(Dialog.Ok).enabled = false
        }
        onAccepted: {
            if (freeVerified.checked)
                dashboard.confirmFreeTier()
        }
        contentItem: CheckBox {
            id: freeVerified
            text: "Я проверил Free Tier в Google AI Studio. Биллинг не подключён."
            onToggled: freeTierDialog.standardButton(Dialog.Ok).enabled = checked
        }
    }


    ScrollView {
        id: scroll
        anchors.fill: parent
        leftPadding: 24
        rightPadding: 24
        contentWidth: availableWidth
        clip: true
        ScrollBar.vertical: HudScrollBar {}
        ColumnLayout {
            width: scroll.availableWidth
            spacing: 16
            Item { Layout.preferredHeight: 5 }
            RowLayout {
                Layout.fillWidth: true
                spacing: 12
                Text {
                    Layout.fillWidth: true
                    text: "JARVIS X"
                    color: "#effaff"
                    font.pixelSize: 27
                    font.weight: Font.DemiBold
                    font.letterSpacing: 1.2
                }
                Text {
                    text: dashboard.provider
                    color: "#8edacc"
                    font.pixelSize: 13
                }
                HudButton {
                    objectName: "layoutMode"
                    text: hudWindow.expanded ? "Компактный" : "Панели"
                    onClicked: hudWindow.expanded = !hudWindow.expanded
                }
            }
            GridLayout {
                id: workspace
                Layout.fillWidth: true
                readonly property bool sideBySide: hudWindow.expanded && width >= 820
                columns: sideBySide ? 2 : 1
                columnSpacing: 16
                rowSpacing: 16

                Rectangle {
                    Layout.fillWidth: true
                    Layout.alignment: Qt.AlignTop
                    Layout.preferredWidth: workspace.sideBySide ? workspace.width * 0.47 : workspace.width
                    Layout.minimumHeight: 340
                    Layout.preferredHeight: 420
                    color: "#0b1722"
                    radius: 22
                    border.color: "#1d3848"
                    gradient: Gradient {
                        GradientStop { position: 0; color: "#142e3d" }
                        GradientStop { position: 1; color: "#08131f" }
                    }
                    ColumnLayout {
                        anchors.fill: parent
                        anchors.margins: 20
                        spacing: 9
                        Item {
                            id: voiceCore
                            objectName: "voiceCore"
                            Layout.alignment: Qt.AlignHCenter
                            Layout.fillHeight: true
                            Layout.preferredWidth: Math.min(parent.width, 290)
                            Layout.minimumHeight: 164
                            readonly property real diameter: Math.min(width, height)
                            readonly property string stage: dashboard.voiceStage
                            readonly property real inputLevel: stage === "listening" ? dashboard.micLevel : 0
                            readonly property bool active: hudWindow.animationsEnabled
                                && hudWindow.visible && hudWindow.visibility !== Window.Minimized
                                && (stage === "listening" || stage === "processing" || stage === "speaking")
                            readonly property color accent: stage === "error" ? "#ff8f87"
                                : stage === "processing" ? "#80aaff" : "#62ebdc"

                            Repeater {
                                model: 4
                                Rectangle {
                                    required property int index
                                    anchors.centerIn: parent
                                    width: voiceCore.diameter * (1 - 0.145 * index)
                                    height: width
                                    radius: width / 2
                                    color: index === 3 ? "#112d3b" : "transparent"
                                    border.color: index === 2 ? voiceCore.accent : "#306075"
                                    opacity: index === 0 ? 0.46 : 0.85
                                }
                            }
                            Item {
                                id: orbit
                                objectName: "voiceCoreOrbit"
                                anchors.centerIn: parent
                                width: voiceCore.diameter * 0.71
                                height: width
                                Rectangle {
                                    anchors.horizontalCenter: parent.horizontalCenter
                                    y: -3
                                    width: 7
                                    height: 7
                                    radius: 4
                                    color: voiceCore.accent
                                }
                                RotationAnimation on rotation {
                                    from: 0
                                    to: 360
                                    duration: 2300
                                    loops: Animation.Infinite
                                    running: voiceCore.active
                                }
                            }
                            Row {
                                anchors.centerIn: parent
                                spacing: 5
                                Repeater {
                                    model: [13, 23, 36, 23, 13]
                                    Rectangle {
                                        required property int modelData
                                        anchors.verticalCenter: parent.verticalCenter
                                        height: modelData * (1 + voiceCore.inputLevel)
                                        width: 4
                                        radius: 2
                                        color: voiceCore.accent
                                        Behavior on height {
                                            enabled: voiceCore.active
                                            NumberAnimation { duration: 105 }
                                        }
                                    }
                                }
                            }
                        }
                        Text {
                            objectName: "voiceStateLabel"
                            Layout.fillWidth: true
                            horizontalAlignment: Text.AlignHCenter
                            wrapMode: Text.Wrap
                            text: dashboard.voiceState
                            textFormat: Text.PlainText
                            color: "#effbff"
                            font.pixelSize: 21
                            font.weight: Font.DemiBold
                        }
                        RowLayout {
                            Layout.alignment: Qt.AlignHCenter
                            HudButton {
                                id: speakOnceButton
                                objectName: "speakOnceButton"
                                text: "Одна команда"
                                enabled: !dashboard.busy && !dashboard.listeningSession
                                onClicked: {
                                    dashboard.setVoiceOptions(speed.value, volume.value, barge.checked, cloud.checked)
                                    dashboard.speakOnce()
                                }
                                Shortcut {
                                    sequence: "Ctrl+Shift+Space"
                                    context: Qt.WindowShortcut
                                    autoRepeat: false
                                    enabled: speakOnceButton.enabled
                                    onActivated: speakOnceButton.click()
                                }
                            }
                            HudButton {
                                objectName: "microphoneButton"
                                primary: true
                                text: dashboard.busy || dashboard.listeningSession ? "Остановить" : "Начать голосовой диалог"
                                onClicked: {
                                    dashboard.setVoiceOptions(speed.value, volume.value, barge.checked, cloud.checked)
                                    dashboard.toggleMicrophone()
                                }
                            }
                        }
                    }
                }

                Rectangle {
                    objectName: "detailPanel"
                    visible: hudWindow.expanded
                    Layout.fillWidth: true
                    Layout.alignment: Qt.AlignTop
                    Layout.minimumWidth: 0
                    Layout.preferredWidth: workspace.sideBySide
                        ? workspace.width * 0.53 - workspace.columnSpacing : workspace.width
                    Layout.preferredHeight: 420
                    radius: 17
                    color: "#0e1c28"
                    border.color: "#203947"
                    ScrollView {
                        id: detailScroll
                        anchors.fill: parent
                        anchors.margins: 16
                        rightPadding: 8
                        contentWidth: availableWidth
                        clip: true
                        ScrollBar.vertical: HudScrollBar {}
                        ColumnLayout {
                            width: detailScroll.availableWidth
                            spacing: 10
                            RowLayout {
                                HudButton {
                                    text: "Диагностика"
                                    primary: !hudWindow.showRoutes && !hudWindow.showSystem
                                    onClicked: {
                                        hudWindow.showRoutes = false
                                        hudWindow.showSystem = false
                                    }
                                }
                                HudButton {
                                    objectName: "routeTab"
                                    text: "Журнал команд"
                                    primary: hudWindow.showRoutes
                                    onClicked: {
                                        hudWindow.routes = dashboard.recentVoiceRoutes()
                                        hudWindow.showSystem = false
                                        hudWindow.showRoutes = true
                                    }
                                }
                                HudButton {
                                    objectName: "systemTab"
                                    text: "Система"
                                    primary: hudWindow.showSystem
                                    onClicked: {
                                        hudWindow.showRoutes = false
                                        hudWindow.showSystem = true
                                    }
                                }
                            }
                            ColumnLayout {
                                id: metricsPanel
                                objectName: "systemPanel"
                                Layout.fillWidth: true
                                visible: hudWindow.showSystem
                                readonly property var sample: systemMetrics.snapshot
                                RowLayout {
                                    Label { text: "Обновление"; color: "#94aec0" }
                                    ComboBox {
                                        model: ["1 с", "2 с", "5 с", "10 с"]
                                        currentIndex: hudWindow.metricIntervalIndex
                                        onActivated: function(index) {
                                            hudWindow.metricIntervalIndex = index
                                        }
                                    }
                                }
                                GridLayout {
                                Layout.fillWidth: true
                                columns: width >= 320 ? 2 : 1
                                columnSpacing: 12
                                rowSpacing: 10
                                MetricRow {
                                    Layout.fillWidth: true
                                    title: "CPU"
                                    reading: hudWindow.reading(metricsPanel.sample.cpu, "%", 0) + " · "
                                             + hudWindow.reading(metricsPanel.sample.cpu_temp, " °C", 0)
                                    history: metricsPanel.sample.cpu_history
                                }
                                MetricRow {
                                    Layout.fillWidth: true
                                    title: metricsPanel.sample.gpu_name || "GPU NVIDIA"
                                    reading: hudWindow.reading(metricsPanel.sample.gpu, "%", 0) + " · "
                                             + hudWindow.reading(metricsPanel.sample.gpu_temp, " °C", 0)
                                    history: metricsPanel.sample.gpu_history
                                }
                                MetricRow {
                                    Layout.fillWidth: true
                                    title: "VRAM"
                                    reading: hudWindow.reading(metricsPanel.sample.vram_used, " МиБ", 0) + " / "
                                             + hudWindow.reading(metricsPanel.sample.vram_total, " МиБ", 0)
                                    history: metricsPanel.sample.vram_history
                                }
                                MetricRow {
                                    Layout.fillWidth: true
                                    title: "RAM"
                                    reading: hudWindow.reading(metricsPanel.sample.ram_used, " ГиБ занято", 1) + " · "
                                             + hudWindow.reading(metricsPanel.sample.ram_available, " ГиБ доступно", 1)
                                    history: metricsPanel.sample.ram_history
                                }
                                MetricRow {
                                    Layout.fillWidth: true
                                    title: "Системный диск"
                                    reading: hudWindow.reading(metricsPanel.sample.disk_free, " ГиБ свободно", 1)
                                             + " · загрузка " + hudWindow.reading(metricsPanel.sample.disk_busy, "%", 0)
                                }
                                }
                            }
                            Label {
                                visible: hudWindow.showRoutes && hudWindow.routes.length === 0
                                text: "Голосовых команд пока нет"
                                color: "#94aec0"
                            }
                            ListView {
                                objectName: "routeHistory"
                                visible: hudWindow.showRoutes
                                Layout.fillWidth: true
                                Layout.preferredHeight: Math.min(290, count * 62)
                                clip: true
                                model: hudWindow.routes
                                delegate: Column {
                                    required property var modelData
                                    width: ListView.view.width
                                    height: 62
                                    spacing: 4
                                    Text {
                                        width: parent.width
                                        text: parent.modelData.command
                                        textFormat: Text.PlainText
                                        elide: Text.ElideRight
                                        color: "#eaf8ff"
                                        font.pixelSize: 15
                                    }
                                    Text {
                                        text: parent.modelData.status + " · " + parent.modelData.route
                                        textFormat: Text.PlainText
                                        color: "#96c1cb"
                                        font.pixelSize: 13
                                    }
                                }
                            }
                            ColumnLayout {
                                Layout.fillWidth: true
                                visible: !hudWindow.showRoutes && !hudWindow.showSystem
                                spacing: 10
                                onVisibleChanged: if (!visible && dashboard) dashboard.hints.reset()
                                Label {
                                    Layout.fillWidth: true
                                    wrapMode: Text.WordWrap
                                    text: "Windows-MCP · Нажатие разрешает один опрос заголовков видимых окон. Только подсказка."
                                    color: "#abc5d6"
                                }
                                RowLayout {
                                    HudButton {
                                        objectName: "hintNotepad"
                                        text: "Блокнот"
                                        enabled: dashboard.hints.ready === true
                                        onClicked: dashboard.hints.check("блокнот")
                                    }
                                    HudButton {
                                        objectName: "hintCalculator"
                                        text: "Калькулятор"
                                        enabled: dashboard.hints.ready === true
                                        onClicked: dashboard.hints.check("калькулятор")
                                    }
                                }
                                Label {
                                    objectName: "hintStatus"
                                    Layout.fillWidth: true
                                    wrapMode: Text.WordWrap
                                    textFormat: Text.PlainText
                                    text: dashboard.hints.status
                                    color: "#abc5d6"
                                }
                                CheckBox {
                                    objectName: "animationSetting"
                                    text: "Анимация ядра"
                                    checked: hudWindow.animationsEnabled
                                    onToggled: hudWindow.animationsEnabled = checked
                                }
                            HudButton {
                                  text: "Проверить локальный WAV"
                                enabled: dashboard.fixtureAvailable && !dashboard.busy
                                onClicked: dashboard.tryFixture()
                            }
                            RowLayout {
                                Layout.fillWidth: true
                                Text {
                                    objectName: "freeTierStatus"
                                    Layout.fillWidth: true
                                    text: "Основная: " + dashboard.primaryProvider + "\n" + dashboard.freeStatus
                                    color: dashboard.freeWarning ? "#ffd28c" : "#a6bbc9"
                                    wrapMode: Text.Wrap
                                    font.pixelSize: 14
                                }
                                HudButton {
                                    objectName: "renewFreeTier"
                                    text: "Продлить Free Tier"
                                    visible: dashboard.canRenew
                                    enabled: !dashboard.busy && !dashboard.listeningSession
                                    onClicked: freeTierDialog.open()
                                }
                            }
                            Text {
                                objectName: "fallbackLabel"
                                Layout.fillWidth: true
                                visible: text.length > 0
                                text: dashboard.fallbackStatus
                                color: "#ffd28c"
                                wrapMode: Text.Wrap
                            }
                            RowLayout {
                                Layout.fillWidth: true
                                enabled: !dashboard.busy && !dashboard.listeningSession
                                Label { text: "Скорость"; color: "#a6bbc9" }
                                Slider { id: speed; from: 0.75; to: 1.35; value: 1; stepSize: 0.05; Layout.fillWidth: true }
                                Label { text: "Громкость"; color: "#a6bbc9" }
                                Slider { id: volume; from: 0; to: 1; value: 0.65; Layout.fillWidth: true }
                            }
                            RowLayout {
                                enabled: !dashboard.busy && !dashboard.listeningSession
                                CheckBox { id: barge; text: "Перебивать голосом в паузах"; checked: false }
                                CheckBox { id: cloud; text: "Gemini для голосовых реплик"; checked: false }
                            }
                            RowLayout {
                                Layout.fillWidth: true
                                ComboBox {
                                    Layout.fillWidth: true
                                    enabled: !dashboard.busy && !dashboard.listeningSession
                                    model: dashboard.inputs
                                    displayText: currentIndex < 0 ? "Выберите микрофон" : currentText
                                    currentIndex: dashboard.inputSelection
                                    onActivated: function(index) { dashboard.selectInput(index) }
                                    Accessible.name: "Устройство ввода"
                                }
                                HudButton {
                                    objectName: "microphoneTest"
                                    text: "Вход"
                                    enabled: !dashboard.busy
                                    onClicked: dashboard.testMicrophone()
                                }
                            }
                                ProgressBar {
                                    objectName: "microphoneMeter"
                                    Layout.fillWidth: true
                                    from: 0
                                    to: 1
                                    value: dashboard.micLevel
                                    Accessible.name: "Уровень микрофона"
                                }
                            RowLayout {
                                Layout.fillWidth: true
                                ComboBox {
                                    Layout.fillWidth: true
                                    enabled: !dashboard.busy
                                    model: dashboard.outputs
                                    currentIndex: dashboard.outputSelection
                                    onActivated: function(index) { dashboard.selectOutput(index) }
                                    Accessible.name: "Устройство вывода"
                                }
                                HudButton {
                                    objectName: "speakerTest"
                                    text: "Озвучивание"
                                    enabled: !dashboard.busy
                                    onClicked: dashboard.testSpeakers()
                                }
                            }
                            HudButton {
                                visible: dashboard.inputSelection < 0
                                text: "Обновить список микрофонов"
                                onClicked: dashboard.discover_devices()
                            }
                            Text {
                                Layout.fillWidth: true
                                text: dashboard.deviceStatus
                                textFormat: Text.PlainText
                                wrapMode: Text.Wrap
                                color: "#a6bbc9"
                                font.pixelSize: 14
                            }
                            RowLayout {
                                Layout.fillWidth: true
                                HudButton {
                                    objectName: "recognitionTest"
                                    text: "Распознавание"
                                    enabled: !dashboard.busy && !dashboard.listeningSession
                                    onClicked: dashboard.testRecognition()
                                }
                                Text {
                                    objectName: "permissionStatus"
                                    Layout.fillWidth: true
                                    text: dashboard.permissionStatus
                                    color: "#a6bbc9"
                                    wrapMode: Text.Wrap
                                    font.pixelSize: 13
                                }
                            }
                            CheckBox {
                                id: routeTranscriptLogging
                                objectName: "routeTranscriptLogging"
                                text: "Записывать голосовые фразы в журналы"
                                checked: true
                                enabled: !dashboard.busy && !dashboard.listeningSession
                                onCheckedChanged: dashboard.setTranscriptLogging(checked)
                            }
                            RowLayout {
                                Layout.fillWidth: true
                                CheckBox {
                                    text: "Держать последнюю запись в памяти"
                                    enabled: !dashboard.busy && !dashboard.listeningSession
                                    onToggled: dashboard.setRecordingEnabled(checked)
                                }
                                HudButton {
                                    objectName: "replayRecording"
                                    text: "Прослушать"
                                    enabled: dashboard.hasRecording && !dashboard.busy && !dashboard.listeningSession
                                    onClicked: dashboard.replayRecording()
                                }
                            }
                            Text {
                                objectName: "timingStatus"
                                Layout.fillWidth: true
                                text: dashboard.timingStatus
                                visible: text.length > 0
                                color: "#61dced"
                                font.pixelSize: 14
                            }
                            Text {
                                objectName: "audioMetrics"
                                Layout.fillWidth: true
                                text: dashboard.audioMetrics
                                textFormat: Text.PlainText
                                wrapMode: Text.Wrap
                                visible: text.length > 0
                                color: "#abc5d6"
                                font.pixelSize: 14
                            }
                            Text { text: "Последние команды"; color: "#a6bbc9"; font.pixelSize: 15 }
                            ListView {
                                Layout.fillWidth: true
                                Layout.preferredHeight: Math.min(115, count * 25)
                                clip: true
                                spacing: 5
                                model: dashboard.history
                                delegate: Text {
                                    required property string modelData
                                    width: ListView.view.width
                                    text: modelData
                                    textFormat: Text.PlainText
                                    color: "#dce9f1"
                                    elide: Text.ElideRight
                                    font.pixelSize: 15
                                }
                            }


                            }
                        }
                    }
                }
            }
            Rectangle {
                Layout.fillWidth: true
                implicitHeight: conversation.implicitHeight + 28
                radius: 16
                color: "#0e1c28"
                border.color: "#203947"
                ColumnLayout {
                    id: conversation
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.top: parent.top
                    anchors.margins: 14
                    spacing: 8
                    RowLayout {
                        Layout.fillWidth: true
                        TextField {
                            id: textPrompt
                            objectName: "textPrompt"
                            Layout.fillWidth: true
                            placeholderText: "Вопрос или команда"
                            placeholderTextColor: "#94aec0"
                            maximumLength: 1500
                            onAccepted: {
                                if (dashboard.submitText(text))
                                    clear()
                            }
                        }
                        HudButton {
                            objectName: "textHelp"
                            text: "Команды"
                            enabled: !dashboard.busy && !dashboard.listeningSession
                            onClicked: dashboard.submitText("/help")
                        }
                        HudButton {
                            objectName: "textSend"
                            text: "Отправить"
                            enabled: !dashboard.busy && textPrompt.text.trim().length > 0
                            onClicked: {
                                if (dashboard.submitText(textPrompt.text))
                                    textPrompt.clear()
                            }
                        }
                    }
                    Text {
                        Layout.fillWidth: true
                        objectName: "recognizedText"
                        textFormat: Text.PlainText
                        text: dashboard.transcript.length ? "Распознано: " + dashboard.transcript : ""
                        visible: text.length > 0
                        color: "#a6bbc9"
                        wrapMode: Text.Wrap
                        maximumLineCount: 2
                        elide: Text.ElideRight
                    }
                    Text {
                        Layout.fillWidth: true
                        objectName: "answerText"
                        text: dashboard.answer
                        textFormat: Text.PlainText
                        color: "#dce9f1"
                        wrapMode: Text.Wrap
                        font.pixelSize: 17
                        maximumLineCount: 12
                        elide: Text.ElideRight
                    }
                    HudButton {
                        objectName: "speakAnswerButton"
                        text: "Озвучить ответ"
                        visible: dashboard.canSpeakAnswer
                        enabled: !dashboard.busy && !dashboard.listeningSession
                        onClicked: dashboard.speakAnswer(speed.value, volume.value)
                    }
                    RowLayout {
                        Layout.fillWidth: true
                        visible: dashboard.timerStatus.length > 0
                        Text {
                            Layout.fillWidth: true
                            text: dashboard.timerStatus
                            textFormat: Text.PlainText
                            color: "#60efda"
                        }
                        HudButton {
                            objectName: "cancelCommandTimer"
                            text: "Отменить таймер"
                            visible: dashboard.timerActive
                            onClicked: dashboard.cancelTimer()
                        }
                    }

                }
            }
            Rectangle {
                Layout.fillWidth: true
                implicitHeight: vision.implicitHeight + 24
                radius: 16
                color: "#0e1c28"
                border.color: "#203947"
                ColumnLayout {
                    id: vision
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.top: parent.top
                    anchors.margins: 12
                    spacing: 6
                    RowLayout {
                        HudButton {
                            id: toggleOcr
                            objectName: "ocrToggle"
                            text: checked ? "Скрыть OCR" : "Локальный OCR"
                            checkable: true
                            onToggled: if (!checked) {
                                fileName.clear()
                                dashboard.ocr.clear()
                            }
                        }
                        Text {
                            Layout.fillWidth: true
                            color: "#8edacc"
                            text: "PNG · без фонового захвата"
                            wrapMode: Text.WordWrap
                        }
                    }
                    ColumnLayout {
                        visible: toggleOcr.checked
                        Layout.fillWidth: true
                        Text {
                            Layout.fillWidth: true
                            color: "#abc5d6"
                            text: "Введите имя PNG из папки test-state-vision. Только тестовые изображения до 4 МиБ."
                            wrapMode: Text.WordWrap
                        }
                        RowLayout {
                            Layout.fillWidth: true
                            TextField {
                                id: fileName
                                objectName: "ocrFile"
                                Layout.fillWidth: true
                                Layout.minimumWidth: 80
                                placeholderText: "demo.png"
                                onTextChanged: dashboard.ocr.clear()
                            }
                            ComboBox {
                                id: language
                                objectName: "ocrLanguage"
                                model: ["ENG", "RUS"]
                                onCurrentIndexChanged: dashboard.ocr.clear()
                            }
                            HudButton {
                                objectName: "ocrRun"
                                property bool stopOnPress: false
                                onPressed: stopOnPress = dashboard.ocr.busy
                                primary: true
                                enabled: dashboard.ocr.busy || fileName.text.length > 0
                                text: dashboard.ocr.busy ? "Стоп" : "Прочитать"
                                onClicked: {
                                    if (stopOnPress || dashboard.ocr.busy)
                                        dashboard.ocr.clear()
                                    else
                                        dashboard.ocr.start(fileName.text, language.currentIndex === 1 ? "rus" : "eng")
                                }
                            }
                        }
                        HudButton {
                            objectName: "checkPng"
                            text: "Проверить PNG для OmniParser"
                            enabled: !dashboard.ocr.busy && fileName.text.length > 0
                            onClicked: dashboard.ocr.checkPng(fileName.text)
                        }
                        Text {
                            objectName: "windowIdentity"
                            Layout.fillWidth: true
                            textFormat: Text.PlainText
                            wrapMode: Text.WrapAnywhere
                            color: "#abc5d6"
                            text: !dashboard.ocr.windowAvailable ? "Изолированный захват окна недоступен."
                                  : dashboard.ocr.windowLabel || "Выбор окна не запускает захват."
                        }
                        Flow {
                            spacing: 6
                            visible: dashboard.ocr.windowAvailable
                            Layout.fillWidth: true
                            HudButton {
                                objectName: "pickWindow"
                                text: "Выбрать окно"
                                enabled: !dashboard.ocr.busy
                                onClicked: dashboard.ocr.pickWindow()
                            }
                            HudButton {
                                objectName: "readWindow"
                                text: "1 кадр и OCR"
                                enabled: !dashboard.ocr.busy && dashboard.ocr.windowLabel.length > 0
                                onClicked: dashboard.ocr.readWindow(language.currentIndex === 1 ? "rus" : "eng")
                            }
                            HudButton {
                                objectName: "cancelWindow"
                                text: "Отмена"
                                enabled: dashboard.ocr.busy || dashboard.ocr.windowLabel.length > 0
                                onClicked: dashboard.ocr.clear()
                            }
                        }
                        Text {
                            Layout.fillWidth: true
                            color: "#abc5d6"
                            wrapMode: Text.WordWrap
                            text: "Недоверенный текст · " + (dashboard.ocr.status || "Проверьте результат вручную.")
                        }
                        ScrollView {
                            Layout.fillWidth: true
                            Layout.preferredHeight: 140
                            visible: dashboard.ocr.text.length > 0
                            clip: true
                            TextArea {
                                objectName: "ocrResult"
                                readOnly: true
                                textFormat: TextEdit.PlainText
                                wrapMode: TextEdit.Wrap
                                color: "#e0f6ff"
                                text: dashboard.ocr.text
                            }
                        }
                    }
                }
            }
            Rectangle {
                visible: hudWindow.expanded
                Layout.fillWidth: true
                implicitHeight: agentSummary.implicitHeight + 24
                radius: 16
                color: "#0e1c28"
                border.color: "#203947"
                ColumnLayout {
                    id: agentSummary
                    anchors.fill: parent
                    anchors.margins: 12
                    spacing: 4
                    Text {
                        objectName: "phaseLabel"
                        text: dashboard.phase
                        color: "#61dced"
                        font.pixelSize: 19
                    }
                    Text {
                        text: "В очереди  " + dashboard.queued + "     Завершено  " + dashboard.completed
                        color: "#dce9f1"
                        font.pixelSize: 16
                    }
                    Text {
                        objectName: "rolesLabel"
                        Layout.fillWidth: true
                        text: dashboard.roles
                        wrapMode: Text.Wrap
                        color: "#a6bbc9"
                        font.pixelSize: 14
                    }
                }
            }
            Item { Layout.preferredHeight: 8 }
        }
    }
}
