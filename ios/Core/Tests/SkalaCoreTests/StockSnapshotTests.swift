import XCTest
import SkalaCore

final class StockSnapshotTests: XCTestCase {
    func testDecodesHarnessStockCard() throws {
        let json = """
        {"code":"005930","name":"삼성전자","chart_url":"https://m.stock.naver.com/fchart/domestic/stock/005930",
         "at":"2026-11-29T05:10:20.000+09:00",
         "points":[{"date":"2026-11-26","close":171500},{"date":"2026-11-27","close":179500}]}
        """
        let stock = try SkalaJSON.decoder().decode(StockSnapshot.self, from: Data(json.utf8))
        XCTAssertEqual(stock, StockSnapshot(code: "005930", name: "삼성전자",
                                            chartUrl: "https://m.stock.naver.com/fchart/domestic/stock/005930",
                                            at: "2026-11-29T05:10:20.000+09:00",
                                            points: [.init(date: "2026-11-26", close: 171500),
                                                     .init(date: "2026-11-27", close: 179500)]))
        XCTAssertEqual(stock.last?.close, 179500)
        XCTAssertEqual(stock.changeRate ?? 0, 4.6647, accuracy: 0.0001)
    }

    func testMissingPointsMeansNoChart() throws {
        let json = #"{"code":"005930","name":"삼성전자","chart_url":"u","at":"2026-11-29T05:10:20.000+09:00"}"#
        let stock = try SkalaJSON.decoder().decode(StockSnapshot.self, from: Data(json.utf8))
        XCTAssertEqual(stock.points, [])
        XCTAssertNil(stock.changeRate)
    }
}
