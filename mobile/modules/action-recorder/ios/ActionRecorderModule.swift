import ExpoModulesCore
import Foundation

public class ActionRecorderModule: Module {
  public func definition() -> ModuleDefinition {
    Name("ActionRecorder")

    Events("ActionRecorderState", "ActionRecorderLevel")

    OnCreate {
      NotificationCenter.default.addObserver(
        forName: .actionRecorderStateChanged,
        object: nil,
        queue: .main
      ) { [weak self] _ in
        Task { @MainActor in
          self?.sendStateEvent()
        }
      }
      NotificationCenter.default.addObserver(
        forName: .actionRecorderLevelChanged,
        object: nil,
        queue: .main
      ) { [weak self] note in
        let level = note.userInfo?["level"] as? Double ?? 0
        Task { @MainActor in
          self?.sendEvent("ActionRecorderLevel", ["level": level])
        }
      }
    }

    AsyncFunction("requestPermission") { () -> Bool in
      await RecordingManager.shared.requestPermission()
    }

    AsyncFunction("getState") { () -> [String: Any?] in
      await self.stateDict()
    }

    AsyncFunction("start") { () -> [String: Any?] in
      try await RecordingManager.shared.start()
      return await self.stateDict()
    }

    AsyncFunction("stop") { () -> [String: Any?] in
      let result = await RecordingManager.shared.stop()
      return [
        "isRecording": false,
        "path": result.path,
        "durationSeconds": result.duration,
      ]
    }

    AsyncFunction("syncSettings") { (baseUrl: String, bearerToken: String) in
      AppGroupStore.baseUrl = baseUrl
      AppGroupStore.bearerToken = bearerToken
    }
  }

  @MainActor
  private func stateDict() -> [String: Any?] {
    let manager = RecordingManager.shared
    return [
      "isRecording": manager.isRecording,
      "startedAt": manager.startedAt.map { $0.timeIntervalSince1970 * 1000 },
      "durationSeconds": manager.durationSeconds,
    ]
  }

  @MainActor
  private func sendStateEvent() {
    sendEvent("ActionRecorderState", stateDict())
  }
}
