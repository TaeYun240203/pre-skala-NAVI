import DeskCore
import XCTest

final class ApprovalLedgerTests: XCTestCase {
    func testC19DuplicateRequest() {
        var ledger = ApprovalLedger()
        XCTAssertTrue(add("a1", to: &ledger))
        XCTAssertFalse(add("a1", to: &ledger))
        XCTAssertEqual(ledger.cards.map(\.state), [.pending])
    }

    func testC20AllowedOnlyOnce() {
        var ledger = withCard()
        XCTAssertEqual(ledger.answer(id: "a1", allow: true), ApproveReply(id: "a1", allow: true))
        XCTAssertEqual(ledger.cards[0].state, .allowed)
        XCTAssertNil(ledger.answer(id: "a1", allow: true))
    }

    func testC21Deny() {
        var ledger = withCard()
        XCTAssertEqual(ledger.answer(id: "a1", allow: false), ApproveReply(id: "a1", allow: false))
        XCTAssertEqual(ledger.cards[0].state, .denied)
    }

    func testC22ExpirePendingOnly() {
        var ledger = withCard()
        _ = add("a2", to: &ledger)
        _ = ledger.answer(id: "a2", allow: true)
        ledger.expireAll()
        XCTAssertNil(ledger.answer(id: "a1", allow: true))
        XCTAssertEqual(ledger.cards.map(\.state), [.expired, .allowed])
    }

    func testC23UndeliveredAfterAnswer() {
        var ledger = withCard()
        _ = add("a2", to: &ledger)
        _ = ledger.answer(id: "a1", allow: true)
        ledger.markUndelivered(id: "a1")
        ledger.markUndelivered(id: "a2")
        XCTAssertEqual(ledger.cards.map(\.state), [.expired, .pending])
    }

    func testC24RemoveAllRestartsSequence() {
        var ledger = withCard()
        _ = add("a2", to: &ledger)
        ledger.removeAll()
        XCTAssertTrue(ledger.cards.isEmpty)
        XCTAssertTrue(add("a1", to: &ledger))
        XCTAssertEqual(ledger.cards[0].seq, 1)
    }

    func testC25FeedAnchoring() {
        var ledger = ApprovalLedger()
        for (index, anchor) in [2, 2, 0, 3, 5].enumerated() {
            _ = ledger.add(id: "a\(index)", kind: "shell", summary: "pwd", anchor: anchor)
        }
        XCTAssertEqual(ApprovalLedger.feed([1, 2, 3], Array(ledger.cards.prefix(4))),
                       [.card(3), .message(1), .message(2), .card(1), .card(2), .message(3), .card(4)])
        XCTAssertEqual(ApprovalLedger.feed([1, 2, 3], Array(ledger.cards.suffix(1))),
                       [.message(1), .message(2), .message(3), .card(5)])
        XCTAssertEqual(ApprovalLedger.feed([], ledger.cards), [.card(1), .card(2), .card(3), .card(4), .card(5)])
    }

    func testC26UnknownIDLeavesLedgerUntouched() {
        var ledger = withCard()
        let original = ledger.cards
        XCTAssertNil(ledger.answer(id: "missing", allow: true))
        ledger.markUndelivered(id: "missing")
        XCTAssertEqual(ledger.cards, original)
    }

    func testC27RepeatedIDAcrossRuns() {
        var ledger = ApprovalLedger()
        ledger.startRun()
        _ = add("a1", to: &ledger)
        ledger.expireAll()
        ledger.startRun()
        XCTAssertTrue(add("a1", to: &ledger))
        XCTAssertNotNil(ledger.answer(id: "a1", allow: true))
        XCTAssertEqual(ledger.cards.map(\.state), [.expired, .allowed])
        XCTAssertEqual(ApprovalLedger.feed([1], ledger.cards), [.card(1), .card(2), .message(1)])
        var pending = withCard()
        pending.startRun()
        XCTAssertEqual(pending.cards[0].state, .expired)
    }

    func testC29CancelOnlyPendingInCurrentRun() {
        var ledger = ApprovalLedger()
        ledger.startRun()
        _ = add("a1", to: &ledger)
        _ = add("a2", to: &ledger)
        _ = ledger.answer(id: "a2", allow: true)
        XCTAssertTrue(ledger.cancel(id: "a1"))
        for id in ["a1", "a2", "a9"] { XCTAssertFalse(ledger.cancel(id: id)) }
        XCTAssertNil(ledger.answer(id: "a1", allow: true))
        XCTAssertEqual(ledger.cards.map(\.state), [.expired, .allowed])

        var next = withCard()
        next.startRun()
        _ = add("a1", to: &next)
        XCTAssertTrue(next.cancel(id: "a1"))
        XCTAssertEqual(next.cards.map(\.state), [.expired, .expired])
    }

    private func add(_ id: String, to ledger: inout ApprovalLedger) -> Bool {
        ledger.add(id: id, kind: "shell", summary: "pwd", anchor: 0)
    }

    private func withCard() -> ApprovalLedger {
        var ledger = ApprovalLedger()
        _ = add("a1", to: &ledger)
        return ledger
    }
}
