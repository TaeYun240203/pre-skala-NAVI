import Foundation

public struct TerminalInput: Encodable {
    public static let maximumBytes = 16 * 1024
    private let type = "input"
    private let data: String

    public static func frame(_ data: String) -> String? {
        guard !data.isEmpty, data.utf8.count <= maximumBytes,
              let encoded = try? JSONEncoder().encode(Self(data: data)) else { return nil }
        return String(decoding: encoded, as: UTF8.self)
    }
}

public enum TerminalIncoming: Equatable {
    case ready(input: Bool)
    case output(String)
    case reset
    case other

    private struct Frame: Decodable {
        private enum CodingKeys: String, CodingKey {
            case type, data, input
        }

        let event: TerminalIncoming

        init(from decoder: Decoder) throws {
            let fields = try decoder.container(keyedBy: CodingKeys.self)
            switch try fields.decode(String.self, forKey: .type) {
            case "ready": event = .ready(input: try fields.decode(Bool.self, forKey: .input))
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

public enum WorkspaceBusy: String, Equatable {
    case starting = "workspace_starting"
    case full = "workspace_full"
    case unavailable = "workspace_unavailable"

    public static func from(status: Int, detail: String?) -> WorkspaceBusy? {
        guard status == 503, let detail else { return nil }
        return WorkspaceBusy(rawValue: detail)
    }

    public static func from(status: Int, body: Data) -> WorkspaceBusy? {
        from(status: status, detail: (try? SkalaJSON.decoder().decode(APIErrorBody.self, from: body))?.detail)
    }
}

public enum SeatOutcome: Equatable {
    case created, replaced, unauthorized, full, unavailable, failed(Int)

    public static func from(status: Int, detail: String?) -> SeatOutcome {
        if status == 401 { return .unauthorized }
        switch WorkspaceBusy.from(status: status, detail: detail) {
        case .full: return .full
        case .unavailable: return .unavailable
        case .starting, nil: return .failed(status)
        }
    }

    public static func from(status: Int, body: Data) -> SeatOutcome {
        guard (200...299).contains(status) else {
            return from(status: status, detail: (try? SkalaJSON.decoder().decode(APIErrorBody.self, from: body))?.detail)
        }
        struct Reply: Decodable { let status: String }
        switch (try? SkalaJSON.decoder().decode(Reply.self, from: body))?.status {
        case "created": return .created
        case "replaced", "connected": return .replaced
        default: return .failed(status)
        }
    }
}

public struct StartingRetries: Equatable {
    public static let delaySeconds = 2
    public static let limit = 10
    public private(set) var used = 0

    public init() {}

    public mutating func next() -> Int? {
        guard used < Self.limit else { return nil }
        used += 1
        return Self.delaySeconds
    }

    public mutating func reset() { used = 0 }
}

public enum TicketStopReason: Equatable {
    case unauthorized, notFound, full
}

public enum TicketOutcome: Equatable {
    case ticket(String)
    case stop(TicketStopReason)
    case starting
    case retry

    public static let maxTicketLength = 128

    public static func from(status: Int, detail: String?) -> TicketOutcome {
        switch WorkspaceBusy.from(status: status, detail: detail) {
        case .starting: return .starting
        case .full: return .stop(.full)
        case .unavailable: return .retry
        case nil: return from(status: status, body: Data())
        }
    }

    public static func from(status: Int, body: Data) -> TicketOutcome {
        if let busy = WorkspaceBusy.from(status: status, body: body) {
            return from(status: status, detail: busy.rawValue)
        }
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

/// GET /workspace/v1/status: 내 컴퓨터(local)와 클라우드 컴퓨터(workspace) 실행기가 중계에 붙어 있는지
public struct ComputerStatus: Decodable, Equatable {
    public struct Target: Decodable, Equatable {
        public let connected: Bool
    }

    public let local: Target
    public let workspace: Target
}
