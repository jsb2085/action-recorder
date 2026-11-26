import Foundation

final class UploadManager: NSObject, URLSessionTaskDelegate {
  static let shared = UploadManager()

  private lazy var session: URLSession = {
    let config = URLSessionConfiguration.background(
      withIdentifier: "com.jacobbartholomew.actionrecorder.upload"
    )
    config.isDiscretionary = false
    config.sessionSendsLaunchEvents = true
    return URLSession(configuration: config, delegate: self, delegateQueue: nil)
  }()

  func upload(fileURL: URL, durationSeconds: Double?) {
    guard let base = AppGroupStore.baseUrl?.trimmingCharacters(in: .whitespacesAndNewlines),
          !base.isEmpty,
          let token = AppGroupStore.bearerToken,
          !token.isEmpty,
          let endpoint = URL(string: base.trimmingCharacters(in: CharacterSet(charactersIn: "/")) + "/recordings")
    else {
      print("[ActionRecorder] Missing server URL or token; skip upload")
      return
    }

    let boundary = "Boundary-\(UUID().uuidString)"
    var request = URLRequest(url: endpoint)
    request.httpMethod = "POST"
    request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
    request.setValue(
      "multipart/form-data; boundary=\(boundary)",
      forHTTPHeaderField: "Content-Type"
    )

    let bodyURL = FileManager.default.temporaryDirectory
      .appendingPathComponent("upload-\(UUID().uuidString).multipart")

    do {
      try Self.writeMultipart(
        to: bodyURL,
        fileURL: fileURL,
        boundary: boundary,
        durationSeconds: durationSeconds
      )
    } catch {
      print("[ActionRecorder] Failed building multipart body: \(error)")
      return
    }

    let task = session.uploadTask(with: request, fromFile: bodyURL)
    task.taskDescription = bodyURL.path
    task.resume()
  }

  private static func writeMultipart(
    to bodyURL: URL,
    fileURL: URL,
    boundary: String,
    durationSeconds: Double?
  ) throws {
    FileManager.default.createFile(atPath: bodyURL.path, contents: nil)
    let handle = try FileHandle(forWritingTo: bodyURL)
    defer { try? handle.close() }

    func append(_ string: String) throws {
      if let data = string.data(using: .utf8) {
        try handle.write(contentsOf: data)
      }
    }

    try append("--\(boundary)\r\n")
    try append(
      "Content-Disposition: form-data; name=\"file\"; filename=\"\(fileURL.lastPathComponent)\"\r\n"
    )
    try append("Content-Type: audio/mp4\r\n\r\n")
    try handle.write(contentsOf: Data(contentsOf: fileURL))
    try append("\r\n")

    if let durationSeconds {
      try append("--\(boundary)\r\n")
      try append("Content-Disposition: form-data; name=\"duration_seconds\"\r\n\r\n")
      try append("\(durationSeconds)\r\n")
    }

    try append("--\(boundary)--\r\n")
  }

  func urlSession(
    _ session: URLSession,
    task: URLSessionTask,
    didCompleteWithError error: Error?
  ) {
    if let path = task.taskDescription {
      try? FileManager.default.removeItem(atPath: path)
    }
    if let error {
      print("[ActionRecorder] Upload failed: \(error)")
    } else {
      print("[ActionRecorder] Upload finished")
    }
  }
}
