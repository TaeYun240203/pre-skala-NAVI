import Foundation

public struct Backoff {
    private var delay: TimeInterval = 1

    public init() {}

    public mutating func next() -> TimeInterval {
        defer { delay = min(30, delay * 2) }
        return delay
    }

    public mutating func reset() {
        delay = 1
    }
}
