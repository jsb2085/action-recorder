import AppIntents
import SwiftUI
import WidgetKit

struct RecordingStateProvider: ControlValueProvider {
  var previewValue: Bool { false }

  func currentValue() async throws -> Bool {
    AppGroupStore.isRecording
  }
}

struct RecordingControlWidget: ControlWidget {
  static let kind = AppGroupStore.controlKind

  var body: some ControlWidgetConfiguration {
    StaticControlConfiguration(
      kind: Self.kind,
      provider: RecordingStateProvider()
    ) { isRecording in
      ControlWidgetToggle(
        "Record",
        isOn: isRecording,
        action: ToggleRecordingIntent()
      ) { isOn in
        Label(
          isOn ? "Recording" : "Record",
          systemImage: isOn ? "stop.circle.fill" : "mic.circle.fill"
        )
      }
    }
    .displayName("Action Recorder")
    .description("Start or stop voice recording")
  }
}
