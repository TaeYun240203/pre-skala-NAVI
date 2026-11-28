import XCTest
import SkalaCore

final class StockSnapshotTests: XCTestCase {
    func testDecodesHarnessStockCard() throws {
        let json = """
        {"code":"005930","name":"삼성전자","chart_url":"https://m.stock.naver.com/fchart/domestic/stock/005930",
         "at":"2026-11-29T05:10:20.000+09:00"}
        """
        let stock = try SkalaJSON.decoder().decode(StockSnapshot.self, from: Data(json.utf8))
        XCTAssertEqual(stock, StockSnapshot(code: "005930", name: "삼성전자",
                                            chartUrl: "https://m.stock.naver.com/fchart/domestic/stock/005930",
                                            at: "2026-11-29T05:10:20.000+09:00"))
    }
}
