import XCTest
import SkalaCore

final class BackoffTests: XCTestCase {
    func testK07BackoffCapsAndResets() {
        var backoff = Backoff()
        XCTAssertEqual((1...7).map { _ in backoff.next() }, [1, 2, 4, 8, 16, 30, 30])
        backoff.reset()
        XCTAssertEqual(backoff.next(), 1)
    }
}
