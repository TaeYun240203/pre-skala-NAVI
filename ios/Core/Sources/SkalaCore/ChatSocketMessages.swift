import Foundation

public enum NaviState: String, Decodable, Sendable {
    case idle, listening, thinking, weighing, working, waiting, success, error
    case needsInput = "needs_input"
}

public struct NaviStateSnapshot: Decodable, Equatable, Sendable {
    public let state: NaviState
    public let revision: Int64

    public init(state: NaviState, revision: Int64) {
        self.state = state
        self.revision = revision
    }

    public static let idle = Self(state: .idle, revision: 0)
}

public enum ChatSocketIncoming: Equatable {
    case ready(lastId: Int, naviState: NaviStateSnapshot? = nil)
    case naviState(NaviStateSnapshot)
    case message(ChatMessage)
    case other

    private struct Frame: Decodable {
        private enum CodingKeys: String, CodingKey {
            case type, lastId, message, naviState
        }

        let event: ChatSocketIncoming

        init(from decoder: Decoder) throws {
            let fields = try decoder.container(keyedBy: CodingKeys.self)
            switch try fields.decode(String.self, forKey: .type) {
            case "ready":
                event = .ready(lastId: try fields.decode(Int.self, forKey: .lastId),
                               naviState: try? fields.decode(NaviStateSnapshot.self, forKey: .naviState))
            case "navi_state":
                event = .naviState(try NaviStateSnapshot(from: decoder))
            case "message":
                event = .message(try fields.decode(ChatMessage.self, forKey: .message))
            default:
                event = .other
            }
        }
    }

    public static func parse(_ text: String) -> ChatSocketIncoming {
        (try? SkalaJSON.decoder().decode(Frame.self, from: Data(text.utf8)))?.event ?? .other
    }
}
