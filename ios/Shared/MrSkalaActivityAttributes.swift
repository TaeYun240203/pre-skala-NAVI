import ActivityKit
import Foundation
import SkalaCore

struct MrSkalaActivityAttributes: ActivityAttributes {
    struct ContentState: Codable, Hashable {
        // Activities created by an earlier app version have no mode in their payload.
        let mode: LiveCardRules.Mode?
        let situation: String
        let bars: [Int]
    }
}
