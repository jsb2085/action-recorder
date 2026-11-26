import AppIntents
import Foundation

struct ToggleRecordingIntent: SetValueIntent, AudioRecordingIntent {
  static var title: LocalizedStringResource = "Toggle Recording"
  static var description = IntentDescription("Start or stop Action Recorder")
  static var openAppWhenRun: Bool = true
  static var isDiscoverable: Bool = true

  @Parameter(title: "Recording")
  var value: Bool

  @MainActor
  func perform() async throws -> some IntentResult {
    if value {
      let allowed = await RecordingManager.shared.requestPermission()
      guard allowed else {
        throw NSError(
          domain: "ActionRecorder",
          code: 2,
          userInfo: [NSLocalizedDescriptionKey: "Microphone permission denied"]
        )
      }
      try RecordingManager.shared.start()
    } else {
      _ = RecordingManager.shared.stop()
    }
    return .result()
  }
}
