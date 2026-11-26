import ActivityKit
import Foundation

struct RecordingAttributes: ActivityAttributes {
  public struct ContentState: Codable, Hashable {
    var startedAt: Date
    var status: String
  }

  var title: String
}
