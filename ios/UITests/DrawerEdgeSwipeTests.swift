import XCTest

@MainActor
final class DrawerEdgeSwipeTests: XCTestCase {
    func testEdgeSwipeOpensDrawerAndStillGoesBackFromSettings() {
        let app = XCUIApplication()
        app.launchArguments = ["-state", "chat-messages"]
        app.launch()

        let menu = app.buttons["chat.menu"]
        XCTAssertTrue(menu.waitForExistence(timeout: 5))
        let settings = app.buttons["drawer.settings"]
        let edge = app.coordinate(withNormalizedOffset: CGVector(dx: 0.01, dy: 0.55))
        let middle = app.coordinate(withNormalizedOffset: CGVector(dx: 0.3, dy: 0.55))
        let right = app.coordinate(withNormalizedOffset: CGVector(dx: 0.85, dy: 0.55))

        middle.press(forDuration: 0.05, thenDragTo: right)
        XCTAssertFalse(settings.exists)
        edge.press(forDuration: 0.05, thenDragTo: right)
        XCTAssertTrue(settings.waitForExistence(timeout: 5))

        settings.tap()
        XCTAssertTrue(app.navigationBars["설정"].waitForExistence(timeout: 5))
        edge.press(forDuration: 0.05, thenDragTo: right)
        XCTAssertTrue(menu.waitForExistence(timeout: 5))
        XCTAssertFalse(settings.exists)
    }
}
