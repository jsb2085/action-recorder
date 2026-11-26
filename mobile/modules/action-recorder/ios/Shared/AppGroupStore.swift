import Foundation

enum AppGroupStore {
  static let suiteName = "group.com.jacobbartholomew.actionrecorder"
  static let isRecordingKey = "isRecording"
  static let startedAtKey = "startedAt"
  static let currentPathKey = "currentPath"
  static let baseUrlKey = "baseUrl"
  static let bearerTokenKey = "bearerToken"
  static let controlKind = "com.jacobbartholomew.actionrecorder.recording"

  static var defaults: UserDefaults {
    UserDefaults(suiteName: suiteName) ?? .standard
  }

  static var isRecording: Bool {
    get { defaults.bool(forKey: isRecordingKey) }
    set { defaults.set(newValue, forKey: isRecordingKey) }
  }

  static var startedAt: Date? {
    get {
      let value = defaults.double(forKey: startedAtKey)
      return value > 0 ? Date(timeIntervalSince1970: value) : nil
    }
    set {
      if let newValue {
        defaults.set(newValue.timeIntervalSince1970, forKey: startedAtKey)
      } else {
        defaults.removeObject(forKey: startedAtKey)
      }
    }
  }

  static var currentPath: String? {
    get { defaults.string(forKey: currentPathKey) }
    set { defaults.set(newValue, forKey: currentPathKey) }
  }

  static var baseUrl: String? {
    get { defaults.string(forKey: baseUrlKey) }
    set { defaults.set(newValue, forKey: baseUrlKey) }
  }

  static var bearerToken: String? {
    get { defaults.string(forKey: bearerTokenKey) }
    set { defaults.set(newValue, forKey: bearerTokenKey) }
  }
}
