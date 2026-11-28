import XCTest
import SkalaCore

final class SkalaTimeTests: XCTestCase {
    func testK16MillisecondsAndTimeZoneRoundTrip() throws {
        for milliseconds in [480, 1, 999, 0] {
            let date = Date(timeIntervalSince1970: 1_790_000_000 + Double(milliseconds) / 1000)
            let encoded = SkalaTime.format(date)
            XCTAssertNotNil(encoded.range(of: #"\.[0-9]{3}(Z|[+-][0-9]{2}:[0-9]{2})$"#,
                                          options: .regularExpression))
            let decoded = try XCTUnwrap(SkalaTime.parse(encoded))
            XCTAssertEqual(Int((decoded.timeIntervalSince1970 * 1000).rounded()),
                           Int((date.timeIntervalSince1970 * 1000).rounded()))
        }
    }

    func testK23AcceptsSecondPrecisionAndRejectsInvalidTime() {
        XCTAssertNotNil(SkalaTime.parse("2026-11-28T12:40:00+09:00"))
        XCTAssertNil(SkalaTime.parse("invalid"))
    }
}
