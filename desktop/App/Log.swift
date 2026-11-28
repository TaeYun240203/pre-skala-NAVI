import Foundation

@MainActor
func log(_ category: String, _ message: String) {
    try? FileHandle.standardError.write(contentsOf: Data("[\(category)] \(message)\n".utf8))
}
