public enum ApprovalState {
    case pending, allowed, denied, expired
}

public struct ApprovalCard: Equatable {
    public let id: String
    public let kind: String
    public let summary: String
    public fileprivate(set) var state: ApprovalState
    public let anchor: Int
    public let seq: Int
    public let run: Int
}

public enum FeedItem: Hashable {
    case message(Int), card(Int)
}

public struct ApprovalLedger {
    public private(set) var cards: [ApprovalCard] = []
    public private(set) var run = 0
    private var current: [String: Int] = [:]

    public init() {}

    public mutating func startRun() {
        expireAll()
        current.removeAll(keepingCapacity: true)
        run += 1
    }

    @discardableResult
    public mutating func add(id: String, kind: String, summary: String, anchor: Int) -> Bool {
        guard current[id] == nil else { return false }
        current[id] = cards.count
        cards.append(ApprovalCard(id: id, kind: kind, summary: summary, state: .pending,
                                  anchor: anchor, seq: cards.count + 1, run: run))
        return true
    }

    public mutating func answer(id: String, allow: Bool) -> ApproveReply? {
        guard let index = current[id], cards[index].state == .pending else { return nil }
        cards[index].state = allow ? .allowed : .denied
        return ApproveReply(id: id, allow: allow)
    }

    public mutating func markUndelivered(id: String) {
        guard let index = current[id], cards[index].state == .allowed || cards[index].state == .denied else { return }
        cards[index].state = .expired
    }

    @discardableResult
    public mutating func cancel(id: String) -> Bool {
        guard let index = current[id], cards[index].state == .pending else { return false }
        cards[index].state = .expired
        return true
    }

    public mutating func expireAll() {
        for index in current.values where cards[index].state == .pending { cards[index].state = .expired }
    }

    public mutating func removeAll() {
        current.removeAll()
        cards.removeAll()
    }

    public static func feed(_ messageIDs: [Int], _ cards: [ApprovalCard]) -> [FeedItem] {
        if messageIDs.isEmpty { return cards.sorted { $0.seq < $1.seq }.map { .card($0.seq) } }
        let sorted = cards.sorted { ($0.anchor, $0.seq) < ($1.anchor, $1.seq) }
        var result: [FeedItem] = []
        result.reserveCapacity(messageIDs.count + sorted.count)
        var next = 0
        for id in messageIDs {
            while next < sorted.count, sorted[next].anchor < id {
                result.append(.card(sorted[next].seq))
                next += 1
            }
            result.append(.message(id))
        }
        result.append(contentsOf: sorted[next...].map { .card($0.seq) })
        return result
    }
}
