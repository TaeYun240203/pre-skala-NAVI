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
        return added
    }

    public func hasGap(before id: Int) -> Bool {
        !messages.isEmpty && id > maxID && id != maxID + 1
    }

    public var openButtonsMessageID: Int? {
        guard let lastAgent = messages.last(where: { $0.role == "agent" }),
              !lastAgent.buttons.isEmpty,
              !messages.contains(where: { $0.role == "user" && $0.replyTo == lastAgent.id })
        else { return nil }
        return lastAgent.id
    }
}
