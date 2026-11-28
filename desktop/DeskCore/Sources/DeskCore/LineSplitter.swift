import Foundation

public struct LineSplitter {
    private let maxLineBytes: Int
    private var buffer = Data()
    private var dropping = false
    public private(set) var droppedCount = 0

    public init(maxLineBytes: Int = 65_536) {
        self.maxLineBytes = max(0, maxLineBytes)
    }

    public mutating func feed(_ chunk: Data) -> [Data] {
        var lines: [Data] = []
        for byte in chunk {
            if byte == 10 {
                if dropping {
                    droppedCount += 1
                    dropping = false
                } else {
                    if buffer.last == 13 { buffer.removeLast() }
                    if !buffer.isEmpty { lines.append(buffer) }
                    buffer.removeAll(keepingCapacity: false)
                }
            } else if !dropping {
                if buffer.count == maxLineBytes {
                    buffer.removeAll(keepingCapacity: true)
                    dropping = true
                } else {
                    buffer.append(byte)
                }
            }
        }
        return lines
    }
}
