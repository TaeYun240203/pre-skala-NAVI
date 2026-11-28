import Foundation

public enum TerminalIncoming: Equatable {
    case output(String)
    case reset
    case other

    private struct Frame: Decodable {
        private enum CodingKeys: String, CodingKey {
            case type, data
        }

        let event: TerminalIncoming

        init(from decoder: Decoder) throws {
            let fields = try decoder.container(keyedBy: CodingKeys.self)
            switch try fields.decode(String.self, forKey: .type) {
            case "output": event = .output(try fields.decode(String.self, forKey: .data))
            case "reset": event = .reset
            default: event = .other
            }
        }
    }

    public static func parse(_ text: String) -> TerminalIncoming {
        (try? SkalaJSON.decoder().decode(Frame.self, from: Data(text.utf8)))?.event ?? .other
    }
}

public enum TicketStopReason: Equatable {
    case unauthorized, notFound
}

public enum TicketOutcome: Equatable {
    case ticket(String)
    case stop(TicketStopReason)
    case retry

    public static let maxTicketLength = 128

    public static func from(status: Int, body: Data) -> TicketOutcome {
        switch status {
        case 401: return .stop(.unauthorized)
        case 404: return .stop(.notFound)
        case 200...299:
            guard let ticket = (try? SkalaJSON.decoder().decode(TicketResponse.self, from: body))?.ticket,
                  (1...maxTicketLength).contains(ticket.utf8.count),
                  ticket.utf8.allSatisfy({ byte in
                      switch byte {
                      case 45, 48...57, 65...90, 95, 97...122: return true
                      default: return false
                      }
                  }) else { return .retry }
            return .ticket(ticket)
        default: return .retry
        }
    }
}
