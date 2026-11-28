public struct ChatTimeline {
    public private(set) var messages: [ChatMessage] = []
    private var seen: Set<Int> = []

    public init() {}

    public var maxID: Int { messages.last?.id ?? 0 }
    public var minID: Int { messages.first?.id ?? 0 }

    @discardableResult
    public mutating func merge(_ incoming: [ChatMessage]) -> [ChatMessage] {
        let added = incoming.filter { seen.insert($0.id).inserted }.sorted { $0.id < $1.id }
        if let first = added.first {
            let needsSort = !messages.isEmpty && first.id < maxID
            messages.append(contentsOf: added)
            if needsSort { messages.sort { $0.id < $1.id } }
        }
        if let cleared = messages.last(where: { $0.kind == "clear" })?.id {
            messages.removeAll { $0.id < cleared }
        }
        return added
    }

    public func hasGap(before id: Int) -> Bool {
        !messages.isEmpty && id > maxID && id != maxID + 1
    }

    public var openButtonsMessageIDs: Set<Int> {
        let answered = Set(messages.filter { $0.role == "user" }.compactMap(\.replyTo))
        return Set(messages.filter {
            $0.role == "agent" && !$0.buttons.isEmpty && !answered.contains($0.id)
        }.map(\.id))
    }
}

public extension ChatMessage {
    var wantsChatAlert: Bool { role == "agent" && notify != "silent" }
}

public struct ChatAlertCursor {
    private var lastAlertID: Int?

    public init() {}

    public mutating func takeLatest(from messages: [ChatMessage]) -> ChatMessage? {
        guard let newest = messages.filter(\.wantsChatAlert).max(by: { $0.id < $1.id }),
              lastAlertID.map({ newest.id > $0 }) ?? true else { return nil }
        lastAlertID = newest.id
        return newest
    }
}
