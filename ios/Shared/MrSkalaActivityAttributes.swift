import ActivityKit
import Foundation

struct MrSkalaActivityAttributes: ActivityAttributes {
    struct ContentState: Codable, Hashable {
        let situation: String
        let bars: [Int]
    }
}
