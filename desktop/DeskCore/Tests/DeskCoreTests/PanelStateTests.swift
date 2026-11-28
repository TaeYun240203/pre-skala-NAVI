import DeskCore
import XCTest

final class PanelStateTests: XCTestCase {
    func testC1PressOpensScreen() {
        var panel = PanelState()
        panel.press(.screen)
        XCTAssertTrue(panel.isOpen)
        XCTAssertEqual(panel.tab, .screen)
        XCTAssertTrue(panel.showsScreen)
    }

    func testC2SecondPressClosesSameTab() {
        var panel = PanelState()
        panel.press(.screen)
        panel.press(.screen)
        XCTAssertFalse(panel.isOpen)
        XCTAssertEqual(panel.tab, .screen)
    }

    func testC3DifferentTabKeepsPanelOpen() {
        var panel = PanelState(isOpen: true)
        panel.press(.terminal)
        XCTAssertTrue(panel.isOpen)
        XCTAssertEqual(panel.tab, .terminal)
        XCTAssertFalse(panel.showsScreen)
        XCTAssertTrue(panel.showsTerminal)
    }

    func testC4PanelRemembersSelection() {
        var panel = PanelState(isOpen: true)
        panel.select(.terminal)
        XCTAssertTrue(panel.showsTerminal)
        panel.close()
        XCTAssertFalse(panel.isOpen)
        panel.setOpen(true)
        XCTAssertTrue(panel.showsTerminal)
    }
}
