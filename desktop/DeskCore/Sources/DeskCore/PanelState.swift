public enum PanelTab: String, CaseIterable {
    case screen, terminal
}

public struct PanelState {
    public private(set) var isOpen: Bool
    public private(set) var tab: PanelTab

    public init(isOpen: Bool = false, tab: PanelTab = .screen) {
        self.isOpen = isOpen
        self.tab = tab
    }

    public var showsScreen: Bool { isOpen && tab == .screen }
    public var showsTerminal: Bool { isOpen && tab == .terminal }

    public mutating func press(_ tab: PanelTab) {
        isOpen = !isOpen || self.tab != tab
        self.tab = tab
    }

    public mutating func select(_ tab: PanelTab) { self.tab = tab }
    public mutating func close() { isOpen = false }
    public mutating func setOpen(_ isOpen: Bool) { self.isOpen = isOpen }
}
