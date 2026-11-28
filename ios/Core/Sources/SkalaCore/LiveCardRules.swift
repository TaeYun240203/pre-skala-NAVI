import Foundation

public enum LiveCardRules {
    public enum Mode: String, Codable, Sendable {
        case microphone
        case location
        case idle

        public init(recording: Bool, locationEnabled: Bool) {
            if recording { self = .microphone }
            else if locationEnabled { self = .location }
            else { self = .idle }
        }

        public var headline: String {
            switch self {
            case .microphone: "함께 듣고 있어요"
            case .location: "지금 곁에 있어요"
            case .idle: "함께하고 싶어요"
            }
        }
    }

    public static let barCount = 12
    public static let maxLevel = 8
    public static let levelThresholds = [130, 260, 519, 1_036, 2_068, 4_125, 8_231, 16_423]
    public static let maxSituationLength = 40
    public static let maxPendingPeaks = 300

    public static func peak(of pcm: Data) -> Int {
        guard pcm.count >= 2 else { return 0 }
        var highest = 0
        for index in stride(from: pcm.startIndex, to: pcm.endIndex - 1, by: 2) {
            let pattern = UInt16(pcm[index]) | UInt16(pcm[index + 1]) << 8
            highest = max(highest, abs(Int(Int16(bitPattern: pattern))))
        }
        return min(highest, 32_767)
    }

    public static func bars(from peaks: [Int]) -> [Int] {
        if peaks.count < barCount {
            return Array(repeating: 0, count: barCount - peaks.count) + peaks.map(level)
        }
        return (0..<barCount).map { index in
            let start = index * peaks.count / barCount
            let end = (index + 1) * peaks.count / barCount
            return level(peaks[start..<end].max() ?? 0)
        }
    }

    public static func situation(_ summary: String?) -> String {
        let oneLine = String((summary ?? "").map { $0.isNewline ? " " : $0 })
            .trimmingCharacters(in: .whitespacesAndNewlines)
        guard oneLine.count > maxSituationLength else { return oneLine }
        return String(oneLine.prefix(maxSituationLength - 1)) + "…"
    }

    private static func level(_ rawValue: Int) -> Int {
        let value = min(max(rawValue, 0), 32_767)
        return levelThresholds.prefix { value >= $0 }.count
    }
}
