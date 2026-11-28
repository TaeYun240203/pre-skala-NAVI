import XCTest
import SkalaCore

final class ChatTimelineTests: XCTestCase {
    private func message(_ id: Int, role: String = "agent", replyTo: Int? = nil,
                         buttons: [String] = [], notify: String? = nil) -> ChatMessage {
        ChatMessage(id: id, role: role, replyTo: replyTo, text: "Message \(id)",
                    buttons: buttons, notify: notify, at: "2026-11-28T09:00:00.000+09:00")
    }

    private func withButtons() -> ChatTimeline {
        var timeline = ChatTimeline()
        timeline.merge([message(1, buttons: ["Yes", "No"])])
        return timeline
    }

    func testK01OrdersMessages() {
        var timeline = ChatTimeline()
        XCTAssertEqual(timeline.merge([message(3), message(1), message(2)]).map(\.id), [1, 2, 3])
        XCTAssertEqual(timeline.messages.map(\.id), [1, 2, 3])
        XCTAssertEqual(timeline.minID, 1)
        XCTAssertEqual(timeline.maxID, 3)
    }

    func testK02DeduplicatesMessages() {
        var timeline = ChatTimeline()
        XCTAssertEqual(timeline.merge([message(1), message(1)]), [message(1)])
        XCTAssertTrue(timeline.merge([message(1)]).isEmpty)
        XCTAssertEqual(timeline.messages, [message(1)])
    }

    func testK03LatestAgentOpensButtons() {
        XCTAssertEqual(withButtons().openButtonsMessageIDs, [1])
    }

    func testK04TypedMessageKeepsButtonsOpen() {
        var timeline = withButtons()
        timeline.merge([message(2, role: "user")])
        XCTAssertEqual(timeline.openButtonsMessageIDs, [1])
    }

    func testK05NewAgentKeepsOldButtons() {
        var timeline = withButtons()
        timeline.merge([message(2)])
        XCTAssertEqual(timeline.openButtonsMessageIDs, [1])
    }

    func testK06ButtonReplyClosesButtons() {
        var timeline = withButtons()
        timeline.merge([message(2, role: "user", replyTo: 1)])
        XCTAssertTrue(timeline.openButtonsMessageIDs.isEmpty)
    }

    func testMultipleUnansweredProposalsStayOpen() {
        var timeline = withButtons()
        timeline.merge([message(2, buttons: ["예약 요청"]), message(3)])
        XCTAssertEqual(timeline.openButtonsMessageIDs, [1, 2])
        timeline.merge([message(4, role: "user", replyTo: 1)])
        XCTAssertEqual(timeline.openButtonsMessageIDs, [2])
    }

    func testChatAlertsSkipSilentMessagesAndDeduplicateCatchUp() {
        var cursor = ChatAlertCursor()
        let first = [message(4), message(2, notify: "alert"), message(5, role: "user"), message(6, notify: "silent")]
        XCTAssertEqual(cursor.takeLatest(from: first)?.id, 4)
        XCTAssertNil(cursor.takeLatest(from: first))
        XCTAssertEqual(cursor.takeLatest(from: [message(5, notify: "alert")])?.id, 5)
    }

    func testK30GapDetection() {
        var timeline = ChatTimeline()
        XCTAssertFalse(timeline.hasGap(before: 100))
        timeline.merge((1...5).map { message($0) })
        XCTAssertFalse(timeline.hasGap(before: 5))
        XCTAssertFalse(timeline.hasGap(before: 6))
        XCTAssertTrue(timeline.hasGap(before: 7))
    }

    func testClearMarkerDropsEarlierMessages() {
        var timeline = withButtons()
        timeline.merge([message(2)])
        let marker = ChatMessage(id: 3, role: "agent", kind: "clear", text: "cleared", at: "2026-11-28T09:01:00.000+09:00")
        timeline.merge([marker])
        XCTAssertEqual(timeline.messages, [marker])
        XCTAssertTrue(timeline.openButtonsMessageIDs.isEmpty)
        timeline.merge([message(4)])
        XCTAssertEqual(timeline.messages.map(\.id), [3, 4])
    }
}
