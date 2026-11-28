import Foundation

public struct SegmentInfo: Equatable {
    public let id: Int
    public let nextStartedAt: Date
    public let remainingBytes: Int
    public let isClosed: Bool
}

public final class AudioSpool: @unchecked Sendable {
    public static let bytesPerSecond = 32_000
    public static let frameBytes = 3_200
    public static let minFrameBytes = 640

    private struct Segment {
        let id: Int
        let startedAt: Date
        var written = 0
        var sent = 0
        var partCount = 0
        var removedParts = 0
        var isClosed = false

        var remaining: Int { written - sent }
    }

    private let directory: URL
    private let maxPartBytes: Int
    private let lock = NSLock()
    private let files = FileManager.default
    private var nextID = 1
    private var segments: [Segment] = []

    public init(directory: URL, maxPartBytes: Int = 9_600_000) {
        precondition(maxPartBytes > 0 && maxPartBytes.isMultiple(of: Self.frameBytes))
        self.directory = directory
        self.maxPartBytes = maxPartBytes
    }

    public func reset() {
        lock.withLock {
            segments.removeAll()
            if files.fileExists(atPath: directory.path) {
                try? files.removeItem(at: directory)
            }
            try? files.createDirectory(at: directory, withIntermediateDirectories: true)
        }
    }

    public func beginSegment(startedAt: Date) {
        lock.withLock {
            closeOpenSegment()
            segments.append(Segment(id: nextID, startedAt: startedAt))
            nextID += 1
        }
    }

    public var hasOpenSegment: Bool {
        lock.withLock { segments.last?.isClosed == false }
    }

    @discardableResult
    public func append(_ data: Data) -> Bool {
        lock.withLock {
            guard !data.isEmpty, data.count.isMultiple(of: 2),
                  let index = segments.indices.last, !segments[index].isClosed else { return false }
            var offset = 0
            do {
                while offset < data.count {
                    let written = segments[index].written
                    let part = written / maxPartBytes
                    let count = min(data.count - offset, maxPartBytes - written % maxPartBytes)
                    let url = partURL(segments[index].id, part)
                    if part == segments[index].partCount {
                        guard files.createFile(atPath: url.path, contents: nil) else {
                            throw CocoaError(.fileWriteUnknown)
                        }
                        segments[index].partCount += 1
                    }
                    let handle = try FileHandle(forWritingTo: url)
                    defer { try? handle.close() }
                    try handle.seekToEnd()
                    try handle.write(contentsOf: data.dropFirst(offset).prefix(count))
                    segments[index].written += count
                    offset += count
                }
                return true
            } catch {
                closeOpenSegment()
                return false
            }
        }
    }

    public func endSegment() {
        lock.withLock { closeOpenSegment() }
    }

    public func current() -> SegmentInfo? {
        lock.withLock {
            guard let segment = segments.first else { return nil }
            let seconds = Double(segment.sent) / Double(Self.bytesPerSecond)
            return SegmentInfo(
                id: segment.id, nextStartedAt: segment.startedAt.addingTimeInterval(seconds),
                remainingBytes: segment.remaining, isClosed: segment.isClosed
            )
        }
    }

    public func read(_ id: Int, maxBytes: Int) -> Data {
        lock.withLock {
            guard maxBytes > 0, maxBytes.isMultiple(of: 2),
                  let index = segments.firstIndex(where: { $0.id == id }) else { return Data() }
            let segment = segments[index]
            let count: Int
            if segment.remaining >= maxBytes {
                count = maxBytes
            } else if !segment.isClosed {
                return Data()
            } else if segment.remaining >= Self.minFrameBytes {
                count = segment.remaining
            } else {
                segments[index].sent = segment.written
                removeSentParts(at: index)
                return Data()
            }

            var result = Data()
            while result.count < count {
                let offset = segment.sent + result.count
                let part = offset / maxPartBytes
                let position = offset % maxPartBytes
                let length = min(count - result.count, maxPartBytes - position)
                do {
                    let handle = try FileHandle(forReadingFrom: partURL(id, part))
                    defer { try? handle.close() }
                    try handle.seek(toOffset: UInt64(position))
                    guard let bytes = try handle.read(upToCount: length), bytes.count == length else {
                        return Data()
                    }
                    result.append(bytes)
                } catch {
                    return Data()
                }
            }
            return result
        }
    }

    public func advance(_ id: Int, bytes: Int) {
        lock.withLock {
            guard bytes > 0, let index = segments.firstIndex(where: { $0.id == id }) else { return }
            segments[index].sent += min(bytes, segments[index].remaining)
            removeSentParts(at: index)
        }
    }

    public func finish(_ id: Int) {
        lock.withLock {
            guard let index = segments.firstIndex(where: { $0.id == id }),
                  segments[index].isClosed, segments[index].remaining == 0 else { return }
            removeSentParts(at: index)
            segments.remove(at: index)
        }
    }

    public var backlogBytes: Int {
        lock.withLock { segments.reduce(0) { $0 + $1.remaining } }
    }

    public func trim(_ maxBytes: Int) {
        lock.withLock {
            var excess = segments.reduce(0) { $0 + $1.remaining } - max(0, maxBytes)
            for index in segments.indices where excess > 0 {
                let frameCount = (excess - 1) / Self.frameBytes + 1
                let dropped = min(segments[index].remaining, frameCount * Self.frameBytes)
                segments[index].sent += dropped
                excess -= dropped
                removeSentParts(at: index)
            }
        }
    }

    private func closeOpenSegment() {
        guard let index = segments.indices.last, !segments[index].isClosed else { return }
        segments[index].isClosed = true
        removeSentParts(at: index)
    }

    private func removeSentParts(at index: Int) {
        let segment = segments[index]
        let end = segment.isClosed && segment.remaining == 0
            ? segment.partCount : segment.sent / maxPartBytes
        for part in segment.removedParts..<end {
            let url = partURL(segment.id, part)
            if files.fileExists(atPath: url.path) {
                do {
                    try files.removeItem(at: url)
                } catch {
                    break
                }
            }
            segments[index].removedParts += 1
        }
    }

    private func partURL(_ id: Int, _ part: Int) -> URL {
        directory.appendingPathComponent("seg-\(id)-part-\(part).pcm")
    }
}
