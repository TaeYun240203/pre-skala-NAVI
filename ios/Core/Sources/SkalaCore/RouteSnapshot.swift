import Foundation

public struct RouteSnapshot: Codable, Equatable {
    public let at: String
    public let origin: Place
    public let destination: Place
    public let recommended: String
    public let options: [Option]

    public var recommendedOption: Option? { options.first { $0.id == recommended } }

    public struct Place: Codable, Equatable {
        public let name: String
        public let lat: Double
        public let lng: Double
    }

    public struct Option: Codable, Equatable {
        public let id: String
        public let label: String
        public let arriveAt: String
        public let path: [Coordinate]
    }

    public struct Coordinate: Codable, Equatable {
        public let lat: Double
        public let lng: Double

        public init(from decoder: Decoder) throws {
            var values = try decoder.unkeyedContainer()
            lat = try values.decode(Double.self)
            lng = try values.decode(Double.self)
            guard values.isAtEnd, (-90...90).contains(lat), (-180...180).contains(lng) else {
                throw DecodingError.dataCorruptedError(in: values, debugDescription: "Expected a [lat, lng] coordinate")
            }
        }

        public func encode(to encoder: Encoder) throws {
            var values = encoder.unkeyedContainer()
            try values.encode(lat)
            try values.encode(lng)
        }
    }
}
