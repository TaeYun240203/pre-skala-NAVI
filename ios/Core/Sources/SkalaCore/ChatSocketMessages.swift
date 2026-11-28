import Foundation

public enum ChatSocketIncoming: Equatable {
    case ready(lastId: Int)
    case message(ChatMessage)
    case other

    private struct Frame: Decodable {
        private enum CodingKeys: String, CodingKey {
            case type, lastId, message
        }

        let event: ChatSocketIncoming

        init(from decoder: Decoder) throws {
            let fields = try decoder.container(keyedBy: CodingKeys.self)
            switch try fields.decode(String.self, forKey: .type) {
            case "ready":
                event = .ready(lastId: try fields.decode(Int.self, forKey: .lastId))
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
