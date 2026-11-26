import SwiftUI
import WidgetKit

@main
struct ActionRecorderWidgetBundle: WidgetBundle {
  var body: some Widget {
    RecordingControlWidget()
    RecordingLiveActivity()
  }
}
