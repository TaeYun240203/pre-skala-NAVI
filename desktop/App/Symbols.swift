import AppKit

@MainActor
enum Symbols {
    static let character = "sparkle"
    static let settings = "gearshape"
    static let profile = "person.text.rectangle"
    static let integrations = "link"
    static let schedules = "calendar"
    static let account = "person.crop.circle"
    static let terminal = "terminal"
    static let display = "display"
    static let send = "arrow.up.circle.fill"
    static let error = "exclamationmark.circle.fill"
    static let dotOn = "circle.fill"
    static let dotOff = "circle"
    static let remoteScreen = "macwindow"
    static let trash = "trash"
    static let accountFace = "person.crop.circle.fill"
    static let close = "xmark"
    static let allowed = "checkmark.circle"
    static let denied = "xmark.circle"
    static let unanswered = "exclamationmark.circle"
    static let unknownKind = "questionmark.circle"
    static let vault = "key"
    static let back = "chevron.left"
    static let vaultChevron = "chevron.right"
    static let vaultCard = "creditcard"
    static let add = "plus"
    static let info = "info.circle"
    static let panelWaiting = "wifi.slash"
    static let panelStopped = "exclamationmark.triangle"
    static let terminalJump = "arrow.down.to.line"

    static func missing() -> [String] {
        [character, settings, profile, integrations, schedules, account, terminal, display,
         send, error, dotOn, dotOff, remoteScreen, trash, accountFace, close,
         allowed, denied, unanswered, unknownKind, vault, back, vaultChevron, vaultCard, add, info,
         panelWaiting, panelStopped, terminalJump].filter {
            NSImage(systemSymbolName: $0, accessibilityDescription: nil) == nil
        }
    }
}
