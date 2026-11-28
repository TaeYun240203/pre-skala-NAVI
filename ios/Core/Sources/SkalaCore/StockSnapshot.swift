import Foundation

public struct StockSnapshot: Codable, Equatable {
    public let code: String
    public let name: String
    public let chartUrl: String
    public let at: String

    public init(code: String, name: String, chartUrl: String, at: String) {
        self.code = code
        self.name = name
        self.chartUrl = chartUrl
        self.at = at
    }
}
