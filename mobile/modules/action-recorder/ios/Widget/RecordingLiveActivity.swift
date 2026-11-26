import ActivityKit
import SwiftUI
import WidgetKit

struct RecordingLiveActivity: Widget {
  var body: some WidgetConfiguration {
    ActivityConfiguration(for: RecordingAttributes.self) { context in
      HStack {
        Image(systemName: "mic.circle.fill")
          .foregroundStyle(.red)
        VStack(alignment: .leading, spacing: 2) {
          Text(context.attributes.title)
            .font(.headline)
          Text(context.state.startedAt, style: .timer)
            .font(.caption)
            .monospacedDigit()
        }
        Spacer()
        Text(context.state.status)
          .font(.caption)
          .foregroundStyle(.secondary)
      }
      .padding(.horizontal, 16)
      .padding(.vertical, 10)
    } dynamicIsland: { context in
      DynamicIsland {
        DynamicIslandExpandedRegion(.leading) {
          Label("Recording", systemImage: "mic.fill")
        }
        DynamicIslandExpandedRegion(.trailing) {
          Text(context.state.startedAt, style: .timer)
            .monospacedDigit()
        }
        DynamicIslandExpandedRegion(.bottom) {
          Text("Action Recorder is capturing audio")
            .font(.caption)
        }
      } compactLeading: {
        Image(systemName: "mic.fill")
          .foregroundStyle(.red)
      } compactTrailing: {
        Text(context.state.startedAt, style: .timer)
          .monospacedDigit()
      } minimal: {
        Image(systemName: "mic.fill")
          .foregroundStyle(.red)
      }
    }
  }
}
