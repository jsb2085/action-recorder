import ActivityKit
import AVFoundation
import Foundation
import WidgetKit

// ControlCenter.reloadControls is available via WidgetKit on iOS 18+.

@MainActor
final class RecordingManager: NSObject {
  static let shared = RecordingManager()

  private var recorder: AVAudioRecorder?
  private var activity: Activity<RecordingAttributes>?
  private var meterTimer: Timer?
  private var inputMeter: InputMeter?
  private(set) var currentFileURL: URL?

  var isRecording: Bool { recorder?.isRecording == true }

  var startedAt: Date? { AppGroupStore.startedAt }

  var durationSeconds: Double {
    guard let startedAt else { return 0 }
    return Date().timeIntervalSince(startedAt)
  }

  func requestPermission() async -> Bool {
    await withCheckedContinuation { continuation in
      AVAudioApplication.requestRecordPermission { allowed in
        continuation.resume(returning: allowed)
      }
    }
  }

  func start() throws {
    if isRecording { return }

    let session = AVAudioSession.sharedInstance()
    try session.setCategory(
      .playAndRecord,
      mode: .default,
      options: [.defaultToSpeaker, .allowBluetooth]
    )
    try session.setActive(true, options: [])

    let dir = recordingsDirectory()
    try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
    let url = dir.appendingPathComponent("\(UUID().uuidString).m4a")
    let settings: [String: Any] = [
      AVFormatIDKey: Int(kAudioFormatMPEG4AAC),
      AVSampleRateKey: 44100,
      AVNumberOfChannelsKey: 1,
      AVEncoderAudioQualityKey: AVAudioQuality.high.rawValue,
    ]

    let recorder = try AVAudioRecorder(url: url, settings: settings)
    recorder.delegate = self
    recorder.isMeteringEnabled = true
    recorder.prepareToRecord()
    guard recorder.record() else {
      throw NSError(
        domain: "ActionRecorder",
        code: 1,
        userInfo: [NSLocalizedDescriptionKey: "Could not start recording"]
      )
    }

    self.recorder = recorder
    self.currentFileURL = url
    let now = Date()
    AppGroupStore.isRecording = true
    AppGroupStore.startedAt = now
    AppGroupStore.currentPath = url.path
    startLiveActivity(startedAt: now)
    startMetering()
    reloadControl()
    NotificationCenter.default.post(name: .actionRecorderStateChanged, object: nil)
  }

  func stop() -> (path: String?, duration: Double) {
    guard let recorder else {
      clearState()
      return (nil, 0)
    }
    let duration = durationSeconds
    let url = recorder.url
    stopMetering()
    recorder.stop()
    self.recorder = nil

    endLiveActivity()
    clearState()
    reloadControl()
    NotificationCenter.default.post(name: .actionRecorderStateChanged, object: nil)

    UploadManager.shared.upload(fileURL: url, durationSeconds: duration)
    return (url.path, duration)
  }

  func toggle() throws {
    if isRecording {
      _ = stop()
    } else {
      try start()
    }
  }

  private func startMetering() {
    stopMetering()
    let meter = InputMeter()
    if meter.start(onLevel: { level in
      DispatchQueue.main.async {
        NotificationCenter.default.post(
          name: .actionRecorderLevelChanged,
          object: nil,
          userInfo: ["level": level]
        )
      }
    }) {
      inputMeter = meter
      return
    }
    let timer = Timer(timeInterval: 0.05, repeats: true) { [weak self] _ in
      Task { @MainActor in
        self?.emitLevel()
      }
    }
    RunLoop.main.add(timer, forMode: .common)
    meterTimer = timer
  }

  private func stopMetering() {
    meterTimer?.invalidate()
    meterTimer = nil
    inputMeter?.stop()
    inputMeter = nil
    NotificationCenter.default.post(
      name: .actionRecorderLevelChanged,
      object: nil,
      userInfo: ["level": 0.0]
    )
  }

  private func emitLevel() {
    guard let recorder, recorder.isRecording else { return }
    recorder.updateMeters()
    let power = recorder.averagePower(forChannel: 0)
    NotificationCenter.default.post(
      name: .actionRecorderLevelChanged,
      object: nil,
      userInfo: ["level": InputMeter.level(fromDecibels: power)]
    )
  }

  private func recordingsDirectory() -> URL {
    let base =
      FileManager.default.containerURL(forSecurityApplicationGroupIdentifier: AppGroupStore.suiteName)
      ?? FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0]
    return base.appendingPathComponent("Recordings", isDirectory: true)
  }

  private func clearState() {
    AppGroupStore.isRecording = false
    AppGroupStore.startedAt = nil
    AppGroupStore.currentPath = nil
    currentFileURL = nil
  }

  private func startLiveActivity(startedAt: Date) {
    guard ActivityAuthorizationInfo().areActivitiesEnabled else { return }
    let attributes = RecordingAttributes(title: "Recording")
    let state = RecordingAttributes.ContentState(startedAt: startedAt, status: "Recording")
    do {
      activity = try Activity.request(
        attributes: attributes,
        content: .init(state: state, staleDate: nil),
        pushType: nil
      )
    } catch {
      print("[ActionRecorder] Live Activity failed: \(error)")
    }
  }

  private func endLiveActivity() {
    let activity = activity
    self.activity = nil
    Task {
      await activity?.end(nil, dismissalPolicy: .immediate)
    }
  }

  private func reloadControl() {
    ControlCenter.shared.reloadControls(ofKind: AppGroupStore.controlKind)
  }
}

extension RecordingManager: AVAudioRecorderDelegate {
  nonisolated func audioRecorderDidFinishRecording(
    _ recorder: AVAudioRecorder,
    successfully flag: Bool
  ) {
    Task { @MainActor in
      if !flag {
        clearState()
        endLiveActivity()
        reloadControl()
        stopMetering()
        NotificationCenter.default.post(name: .actionRecorderStateChanged, object: nil)
      }
    }
  }
}

extension Notification.Name {
  static let actionRecorderStateChanged = Notification.Name(
    "ActionRecorderStateChanged"
  )
  static let actionRecorderLevelChanged = Notification.Name(
    "ActionRecorderLevelChanged"
  )
}

/// Reads the live microphone buffers. AVAudioRecorder's meter stays at silence
/// in the simulator, so the waveform uses these samples instead.
private final class InputMeter: @unchecked Sendable {
  private let engine = AVAudioEngine()
  private var tapping = false

  func start(onLevel: @escaping @Sendable (Double) -> Void) -> Bool {
    let input = engine.inputNode
    let format = input.outputFormat(forBus: 0)
    guard format.sampleRate > 0, format.channelCount > 0 else { return false }

    input.installTap(onBus: 0, bufferSize: 1024, format: format) { buffer, _ in
      onLevel(Self.level(from: buffer))
    }
    tapping = true
    do {
      try engine.start()
      return true
    } catch {
      input.removeTap(onBus: 0)
      tapping = false
      return false
    }
  }

  func stop() {
    guard tapping else { return }
    engine.inputNode.removeTap(onBus: 0)
    engine.stop()
    tapping = false
  }

  static func level(fromDecibels power: Float) -> Double {
    let minDb: Float = -50
    let clamped = max(minDb, min(0, power))
    return Double((clamped - minDb) / -minDb)
  }

  static func level(from buffer: AVAudioPCMBuffer) -> Double {
    let frames = Int(buffer.frameLength)
    guard frames > 0 else { return 0 }

    var sum: Float = 0
    if let channels = buffer.floatChannelData {
      let samples = channels[0]
      for index in 0..<frames {
        let sample = samples[index]
        sum += sample * sample
      }
    } else if let channels = buffer.int16ChannelData {
      let samples = channels[0]
      let scale: Float = 1 / 32768
      for index in 0..<frames {
        let sample = Float(samples[index]) * scale
        sum += sample * sample
      }
    } else {
      return 0
    }

    let rms = sqrt(sum / Float(frames))
    let decibels = 20 * log10(max(rms, 0.000_01))
    return level(fromDecibels: decibels)
  }
}
