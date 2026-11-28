import XCTest
import SkalaCore

final class ChatTimelineTests: XCTestCase {
    private func message(_ id: Int, role: String = "agent", replyTo: Int? = nil,
                         buttons: [String] = []) -> ChatMessage {
        ChatMessage(id: id, role: role, replyTo: replyTo, text: "Message \(id)",
                    buttons: buttons, at: "2026-11-28T09:00:00.000+09:00")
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
        XCTAssertEqual(withButtons().openButtonsMessageID, 1)
    }

    func testK04TypedMessageKeepsButtonsOpen() {
        var timeline = withButtons()
        timeline.merge([message(2, role: "user")])
        XCTAssertEqual(timeline.openButtonsMessageID, 1)
    }

    func testK05NewAgentClosesOldButtons() {
        var timeline = withButtons()
        timeline.merge([message(2)])
        XCTAssertNil(timeline.openButtonsMessageID)
    }

    func testK06ButtonReplyClosesButtons() {
        var timeline = withButtons()
        timeline.merge([message(2, role: "user", replyTo: 1)])
        XCTAssertNil(timeline.openButtonsMessageID)
    }

    func testK30GapDetection() {
        var timeline = ChatTimeline()
        XCTAssertFalse(timeline.hasGap(before: 100))
        timeline.merge((1...5).map { message($0) })
        XCTAssertFalse(timeline.hasGap(before: 5))
        XCTAssertFalse(timeline.hasGap(before: 6))
        XCTAssertTrue(timeline.hasGap(before: 7))
    }
}
