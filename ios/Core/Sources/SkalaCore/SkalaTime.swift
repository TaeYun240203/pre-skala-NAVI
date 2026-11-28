import Foundation

public enum SkalaTime {
    public static func format(_ date: Date) -> String {
        formatter().string(from: date)
    }

    public static func parse(_ value: String) -> Date? {
        let parser = formatter()
        if let date = parser.date(from: value) { return date }
        parser.formatOptions = [.withInternetDateTime]
        return parser.date(from: value)
    }

    private static func formatter() -> ISO8601DateFormatter {
        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        formatter.timeZone = .current
        return formatter
    }
}
