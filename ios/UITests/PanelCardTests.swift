import XCTest

@MainActor
final class PanelCardTests: XCTestCase {
    func testDrawerOpensEachPanelAndChatBackgroundClosesIt() {
        let app = XCUIApplication()
        app.launchArguments = ["-state", "chat-messages"]
        app.launch()
        let card = app.descendants(matching: .any)["panel.card"]
        let background = app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.6))
        for id in ["chat.location", "chat.terminal", "chat.monitor"] {
            let menu = app.buttons["chat.menu"]
            XCTAssertTrue(menu.waitForExistence(timeout: 5), id)
            menu.tap()
            let item = app.buttons[id]
            XCTAssertTrue(item.waitForExistence(timeout: 5), id)
            item.tap()
            XCTAssertTrue(card.waitForExistence(timeout: 5), "card after \(id)")
            background.tap()
            XCTAssertTrue(card.waitForNonExistence(timeout: 5), "card closed by background tap after \(id)")
        }
    }
}
