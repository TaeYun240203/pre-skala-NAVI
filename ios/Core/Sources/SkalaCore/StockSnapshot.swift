import Foundation

public struct StockSnapshot: Codable, Equatable {
    public let code: String
    public let name: String
    public let chartUrl: String
    public let at: String
    public let points: [Point]

    public struct Point: Codable, Equatable {
        public let date: String
        public let close: Double

        public init(date: String, close: Double) {
            self.date = date
            self.close = close
        }
    }

    public var last: Point? { points.last }

    public var changeRate: Double? {
        guard points.count >= 2 else { return nil }
        let previous = points[points.count - 2].close
        return (points[points.count - 1].close - previous) / previous * 100
    }

    public init(code: String, name: String, chartUrl: String, at: String, points: [Point] = []) {
        self.code = code
        self.name = name
        self.chartUrl = chartUrl
        self.at = at
        self.points = points
    }

    private enum CodingKeys: String, CodingKey {
        case code, name, chartUrl, at, points
    }

    public init(from decoder: Decoder) throws {
        let values = try decoder.container(keyedBy: CodingKeys.self)
        self.init(
            code: try values.decode(String.self, forKey: .code),
            name: try values.decode(String.self, forKey: .name),
            chartUrl: try values.decode(String.self, forKey: .chartUrl),
            at: try values.decode(String.self, forKey: .at),
            points: try values.decodeIfPresent([Point].self, forKey: .points) ?? []
        )
    }
}
