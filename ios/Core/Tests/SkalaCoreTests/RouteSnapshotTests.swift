import XCTest
import SkalaCore

final class RouteSnapshotTests: XCTestCase {
    private func snapshot(path: String = "[[37.4979,127.0276],[37.5088,127.0631]]",
                          recommended: String = "o2") throws -> RouteSnapshot {
        let json = """
        {"at":"2026-11-29T18:30:00.000+09:00",
         "origin":{"name":"origin","lat":37.4979,"lng":127.0276},
         "destination":{"name":"destination","lat":37.5088,"lng":127.0631},
         "recommended":"\(recommended)","extra":{"ignored":true},"options":[
           {"id":"o1","label":"subway","arrive_at":"2026-11-29T18:43:00.000+09:00","path":[]},
           {"id":"o2","label":"taxi","arrive_at":"2026-11-29T18:45:00.000+09:00",
            "minutes":15,"cost_won":7800,"excluded":[],"path":\(path)}
         ]}
        """
        return try SkalaJSON.decoder().decode(RouteSnapshot.self, from: Data(json.utf8))
    }

    func testRecommendedOptionAndCoordinateOrderRoundTrip() throws {
        let route = try snapshot()
        let option = try XCTUnwrap(route.recommendedOption)
        XCTAssertEqual(option.id, "o2")
        XCTAssertEqual(option.arriveAt, "2026-11-29T18:45:00.000+09:00")
        XCTAssertEqual(option.path.count, 2)
        XCTAssertEqual(option.path[0].lat, 37.4979)
        XCTAssertEqual(option.path[0].lng, 127.0276)
        XCTAssertEqual(option.path[1].lat, route.destination.lat)
        XCTAssertEqual(option.path[1].lng, route.destination.lng)
        let encoded = try SkalaJSON.encoder().encode(route)
        XCTAssertEqual(try SkalaJSON.decoder().decode(RouteSnapshot.self, from: encoded), route)
    }

    func testEmptyPathAndUnknownRecommendation() throws {
        XCTAssertEqual(try snapshot(path: "[]").recommendedOption?.path, [])
        XCTAssertNil(try snapshot(recommended: "missing").recommendedOption)
    }

    func testLargePathAndInvalidCoordinates() throws {
        let path = "[" + Array(repeating: "[37.4979,127.0276]", count: 300).joined(separator: ",") + "]"
        XCTAssertEqual(try snapshot(path: path).recommendedOption?.path.count, 300)
        for invalid in ["[[]]", "[[37.4979]]", "[[37.4979,127.0276,1]]", "[[91,127]]", "[[37,181]]"] {
            XCTAssertThrowsError(try snapshot(path: invalid))
        }
    }
}
