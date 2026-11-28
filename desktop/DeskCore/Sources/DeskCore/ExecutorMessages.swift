import Foundation

public enum ExecutorIncoming: Equatable {
    case state(connected: Bool)
    case approveRequest(id: String, kind: String, summary: String)
    case approveCancel(id: String)
    case other

    public static func parse(_ data: Data) -> Self {
        guard String(data: data, encoding: .utf8) != nil,
              let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let type = object["type"] as? String else { return .other }
        switch type {
        case "state":
            guard let connected = jsonBoolean(object["connected"]) else { return .other }
            return .state(connected: connected)
        case "approve_request":
            guard let id = object["id"] as? String, !id.isEmpty,
                  let kind = object["kind"] as? String,
                  let summary = object["summary"] as? String, !summary.isEmpty else { return .other }
            return .approveRequest(id: id, kind: kind, summary: summary)
        case "approve_cancel":
            guard let id = object["id"] as? String, !id.isEmpty else { return .other }
            return .approveCancel(id: id)
        default:
            return .other
        }
    }
}

public struct ApproveReply: Equatable {
    public let id: String
    public let allow: Bool

    public init(id: String, allow: Bool) {
        self.id = id
        self.allow = allow
    }

    public func line() -> Data {
        // JSONSerialization can encode every value in this fixed object.
        var data = try! JSONSerialization.data(withJSONObject: ["type": "approve_reply", "id": id, "allow": allow])
        data.append(10)
        return data
    }
}
