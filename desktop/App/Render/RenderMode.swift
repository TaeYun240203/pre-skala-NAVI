import AppKit
import DeskCore
import SkalaCore
import SwiftUI

extension EnvironmentValues {
    @Entry var renderMode = false
}

@main
@MainActor
enum AppMain {
    private(set) static var previewState: RenderState?

    static func main() {
        let arguments = ProcessInfo.processInfo.arguments
        func value(after flag: String) -> String? {
            guard let index = arguments.firstIndex(of: flag), index + 1 < arguments.count else { return nil }
            return arguments[index + 1]
        }

        if arguments.contains("-render") {
            guard let path = value(after: "-render"), path.hasPrefix("/") else {
                log("render", "failed expected an absolute output path")
                exit(1)
            }
            var states = RenderState.allCases
            if arguments.contains("-only") {
                guard let name = value(after: "-only"), let state = RenderState(rawValue: name) else {
                    log("render", "failed expected a known state after -only")
                    exit(1)
                }
                states = [state]
            }
            let app = NSApplication.shared
            let delegate = RenderDelegate(directory: URL(fileURLWithPath: path, isDirectory: true), states: states)
            app.setActivationPolicy(.accessory)
            app.delegate = delegate
            withExtendedLifetime(delegate) { app.run() }
        } else {
            if arguments.contains("-state") {
                let state = value(after: "-state").flatMap(RenderState.init(rawValue:)) ?? .main
                previewState = state
                log("app", "state name=\(state.rawValue)")
            }
            MrSkalaDesktopApp.main()
        }
    }
}

struct PreviewData {
    var profile: PageLoad<User>?
    var integrations: PageLoad<IntegrationsResponse>?
    var schedules: PageLoad<[Schedule]>?
    var account: PageLoad<User>?
    var vault: VaultListState?
    var vaultForm: VaultFormPreview?
}

enum RenderState: String, CaseIterable {
    case login, loginError = "login-error", main, chatEmpty = "chat-empty"
    case chatReplies = "chat-replies", chatError = "chat-error"
    case screenNotConfigured = "panel-screen-notconfigured", screenConnecting = "panel-screen-connecting"
    case screenConnected = "panel-screen-connected", screenWaiting = "panel-screen-waiting", screenStopped = "panel-screen-stopped"
    case terminalNotConfigured = "panel-terminal-notconfigured", terminalConnecting = "panel-terminal-connecting"
    case terminalConnected = "panel-terminal-connected", terminalWaiting = "panel-terminal-waiting"
    case terminalStopped = "panel-terminal-stopped", terminalScrolled = "panel-terminal-scrolled"
    case approvalWaiting = "approval-waiting", approvalAllowed = "approval-allowed", approvalDenied = "approval-denied"
    case approvalUnanswered = "approval-unanswered", approvalOtherKind = "approval-other-kind"
    case executorDisconnected = "executor-disconnected"
    case settings, profile, integrations, integrationsDisconnected = "integrations-disconnected"
    case schedules, schedulesEmpty = "schedules-empty", schedulesLoading = "schedules-loading"
    case schedulesFailed = "schedules-failed", account
    case vaultList = "vault-list", vaultLoading = "vault-loading", vaultEmpty = "vault-empty"
    case vaultFailed = "vault-failed", vaultNotConfigured = "vault-notconfigured"
    case vaultAddLogin = "vault-add-login", vaultAddCard = "vault-add-card", vaultAddInvalid = "vault-add-invalid"

    var isSheet: Bool { sheet != nil }

    private var sheet: SidebarItem? {
        switch self {
        case .settings: .settings
        case .profile, .vaultList, .vaultLoading, .vaultEmpty, .vaultFailed, .vaultNotConfigured,
             .vaultAddLogin, .vaultAddCard, .vaultAddInvalid: .profile
        case .integrations, .integrationsDisconnected: .integrations
        case .schedules, .schedulesEmpty, .schedulesLoading, .schedulesFailed: .schedules
        case .account: .account
        default: nil
        }
    }

    @MainActor
    func apply(to model: AppModel) {
        model.isPreview = true
        model.login.backend = nil
        model.chat.isPreview = true
        model.executor.isPreview = true

        let signedIn = self != .login && self != .loginError
        model.login.userId = signedIn ? Self.user.userId : nil
        model.login.accessToken = signedIn ? "preview" : nil
        model.login.name = signedIn ? Self.user.name : nil
        model.login.errorText = self == .loginError ? "들어가지 못했어요. 연결을 확인하고 다시 해 주세요" : nil
        model.executor.isConnected = self != .executorDisconnected && self != .integrationsDisconnected
        model.panel = PanelState(isOpen: false, tab: .screen)
        model.screen.showForRender(.connected)
        model.terminal.showForRender(.connected, text: Self.terminalText)
        model.sheet = sheet
        model.previewData = makePreviewData()

        guard signedIn else { return }
        model.chat.hasOlder = self != .chatEmpty
        if self != .chatEmpty { model.chat.timeline.merge(Self.messages) }

        switch self {
        case .chatReplies:
            model.chat.timeline.merge([Self.replyMessage])
        case .chatError:
            model.chat.errorText = "보내지 못했어요. 연결을 확인해 주세요."
            model.chat.pendingSend = PendingSend(text: "알람 확인해 줘", clientId: "preview", replyTo: nil)
        case .screenNotConfigured: showScreen(.notConfigured, on: model)
        case .screenConnecting: showScreen(.connecting, on: model)
        case .screenConnected: showScreen(.connected, on: model)
        case .screenWaiting: showScreen(.waiting, on: model)
        case .screenStopped: showScreen(.stopped(.notFound), on: model)
        case .terminalNotConfigured: showTerminal(.notConfigured, on: model, text: "")
        case .terminalConnecting: showTerminal(.connecting, on: model, text: "")
        case .terminalConnected: showTerminal(.connected, on: model, text: Self.terminalText)
        case .terminalWaiting: showTerminal(.waiting, on: model, text: Self.terminalText)
        case .terminalStopped: showTerminal(.stopped(.notFound), on: model, text: Self.terminalText)
        case .terminalScrolled:
            let text = (1...30).map { "mrskala ~ > echo \($0)\n\($0)" }.joined(separator: "\n")
            showTerminal(.connected, on: model, text: text, scrolledUp: true)
        case .approvalWaiting, .approvalAllowed, .approvalDenied, .approvalUnanswered, .approvalOtherKind:
            model.chat.timeline.merge([Self.approvalMessage])
            showApproval(on: model)
        case .vaultList, .vaultLoading, .vaultEmpty, .vaultFailed, .vaultNotConfigured:
            model.profilePage = .vault
        case .vaultAddLogin, .vaultAddCard, .vaultAddInvalid:
            model.profilePage = .vaultAdd
        default: break
        }
    }

    @MainActor
    private func showScreen(_ display: PanelDisplay, on model: AppModel) {
        model.panel = PanelState(isOpen: true, tab: .screen)
        model.screen.showForRender(display)
    }

    @MainActor
    private func showTerminal(_ display: PanelDisplay, on model: AppModel, text: String, scrolledUp: Bool = false) {
        model.panel = PanelState(isOpen: true, tab: .terminal)
        model.terminal.showForRender(display, text: text, scrolledUp: scrolledUp)
    }

    @MainActor
    private func showApproval(on model: AppModel) {
        let id = "preview-approval"
        let otherKind = self == .approvalOtherKind
        model.executor.ledger.startRun()
        model.executor.ledger.add(id: id, kind: otherKind ? "computer" : "shell",
                                  summary: otherKind ? "open https://portal.example.ac.kr" : "ls ~/Documents",
                                  anchor: model.chat.timeline.maxID)
        switch self {
        case .approvalAllowed: _ = model.executor.ledger.answer(id: id, allow: true)
        case .approvalDenied: _ = model.executor.ledger.answer(id: id, allow: false)
        case .approvalUnanswered: model.executor.ledger.expireAll()
        default: break
        }
    }

    private func makePreviewData() -> PreviewData {
        let schedules: PageLoad<[Schedule]>
        switch self {
        case .schedulesEmpty: schedules = .loaded([])
        case .schedulesLoading: schedules = .loading
        case .schedulesFailed: schedules = .failed("불러오지 못했어요")
        default: schedules = .loaded(Self.scheduleRows)
        }

        let vault: VaultListState
        switch self {
        case .vaultLoading: vault = .loading
        case .vaultEmpty: vault = .empty
        case .vaultFailed: vault = .failed("목록을 불러오지 못했어요")
        case .vaultNotConfigured: vault = .notConfigured
        default: vault = .list(Self.vaultItems)
        }

        var form = VaultForm()
        if self == .vaultAddLogin {
            form.site = "https://portal.example.ac.kr"
            form.label = "학교 포탈"
            form.username = "minji24"
            form.password = "examplex"
        } else if self == .vaultAddCard || self == .vaultAddInvalid {
            let valid = self == .vaultAddCard
            form.kind = .card
            form.site = valid ? "https://shop.example.com" : "https://shop.example.com/pay"
            form.label = "카드"
            form.cardNumber = valid ? "1234 5678 9012 3456" : "1234 56"
            form.cardExpiry = valid ? "12/28" : "13/28"
            form.cardCvc = valid ? "123" : "12"
        }

        return PreviewData(profile: .loaded(Self.user), integrations: .loaded(Self.googleServices),
                           schedules: schedules, account: .loaded(Self.user), vault: vault,
                           vaultForm: VaultFormPreview(form: form))
    }

    private static func decode<Value: Decodable>(_ type: Value.Type, _ json: String) -> Value {
        do {
            return try SkalaJSON.decoder().decode(type, from: Data(json.utf8))
        } catch {
            preconditionFailure("A bundled \(type) preview could not be decoded")
        }
    }

    private static let messages = decode([ChatMessage].self, """
    [
      {"id":1,"role":"agent","kind":"reply","text":"11월 30일 강의는 휴강이에요","at":"2026-11-28T08:00:00+09:00"},
      {"id":2,"role":"user","source":"typed","text":"알람 꺼 줘","at":"2026-11-28T08:01:00+09:00"},
      {"id":3,"role":"agent","kind":"reply","text":"아침 알람을 껐어요","at":"2026-11-28T08:02:00+09:00"}
    ]
    """)

    private static let replyMessage = decode(ChatMessage.self, """
    {"id":4,"role":"agent","kind":"reply","text":"12월 1일 아침 알람도 취소할까요?",
     "buttons":["취소해 줘","그대로 둬"],"at":"2026-11-28T08:03:00+09:00"}
    """)

    private static let approvalMessage = decode(ChatMessage.self, """
    {"id":4,"role":"user","source":"typed","text":"문서 폴더에 뭐가 있어?","at":"2026-11-28T08:03:00+09:00"}
    """)

    private static let user = decode(User.self, """
    {"user_id":"u_preview","name":"민지","email":"minji@example.com","plan":"free","profile":{"age":24,"phone":"010-1234-5678"}}
    """)

    private static let googleServices = decode(IntegrationsResponse.self, """
    {"google":{"connected":true,"email":"minji@example.com","services":["calendar","gmail"]},
     "slack":{"connected":false,"status":"disconnected","team_id":null,"team_name":null,"slack_user_id":null}}
    """)

    private static let scheduleRows = decode([Schedule].self, """
    [
      {"schedule_id":"daily","title":"매일 9시 뉴스 수집","repeat":"daily","enabled":true,
       "next_at":"2026-11-28T09:00:00+09:00","created_at":"2026-11-27T12:00:00+09:00"},
      {"schedule_id":"weekdays","title":"평일 7시 모닝콜","repeat":"weekdays","enabled":true,
       "next_at":"2026-11-30T07:00:00+09:00","created_at":"2026-11-27T12:00:00+09:00"},
      {"schedule_id":"weekly","title":"포탈 새 과제 알림","repeat":"weekly","enabled":false,
       "created_at":"2026-11-27T12:00:00+09:00"}
    ]
    """)

    private static let vaultItems = decode([VaultItem].self, """
    [
      {"id":"preview-1","site":"https://portal.example.ac.kr","kind":"login","label":"학교 포탈","fields":["username","password"]},
      {"id":"preview-2","site":"https://shop.example.com","kind":"login","label":"쇼핑몰","fields":["username","password"]},
      {"id":"preview-3","site":"https://shop.example.com","kind":"card","label":"카드",
       "fields":["card_number","card_expiry","card_cvc"],"hint":"1234"}
    ]
    """)

    private static let terminalText = """
    mrskala ~ > ls ~/Documents
    강의자료  과제  사진
    mrskala ~ > cat ~/Documents/과제/README.txt
    자료구조 과제 3: 12월 1일까지 제출
    mrskala ~ > open https://portal.example.ac.kr
    mrskala ~ >
    """
}

@MainActor
final class RenderDelegate: NSObject, NSApplicationDelegate {
    private let directory: URL
    private let states: [RenderState]

    init(directory: URL, states: [RenderState]) {
        self.directory = directory
        self.states = states
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        Task { await render() }
    }

    private func render() async {
        do {
            try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        } catch {
            log("render", "failed could not create output directory")
            exit(1)
        }

        var count = 0
        for state in states {
            let window = makeWindow(for: state)
            for (appearance, variant): (NSAppearance.Name, String) in [(.aqua, "light"), (.darkAqua, "dark")] {
                window.appearance = NSAppearance(named: appearance)
                try? await Task.sleep(for: .milliseconds(1_500))
                let name = "mac-\(state.rawValue)-\(variant).png"
                do {
                    try capture(window, to: directory.appendingPathComponent(name), isSheet: state.isSheet)
                    count += 1
                    log("render", "wrote \(name)")
                } catch {
                    log("render", "failed \(name)")
                }
            }
            window.close()
        }
        log("render", "done count=\(count)")
        if count != states.count * 2 { exit(1) }
        NSApp.terminate(nil)
    }

    private func makeWindow(for state: RenderState) -> RenderWindow {
        let model = AppModel()
        state.apply(to: model)
        let mask: NSWindow.StyleMask = state.isSheet
            ? [.titled, .fullSizeContentView]
            : [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView]
        let size = state.isSheet ? CGSize(width: Size.macSheet.width, height: Size.macSheet.height + 32) : Size.macWindow
        let window = RenderWindow(contentRect: CGRect(origin: .zero, size: size),
                                  styleMask: mask, backing: .buffered, defer: false)
        window.isReleasedWhenClosed = false
        window.title = "mr.skala"
        if state.isSheet {
            window.titlebarAppearsTransparent = true
            window.titleVisibility = .hidden
        } else {
            window.toolbarStyle = .unified
        }

        let view = Group {
            if let item = model.sheet {
                SheetContent(item: item, model: model)
            } else if model.login.isSignedIn {
                MainView(model: model)
            } else {
                LoginView(login: model.login)
            }
        }
        .environment(\.renderMode, true)
        .environment(\.controlActiveState, .key)
        .environment(\.locale, Locale(identifier: "ko_KR"))

        let host = NSHostingView(rootView: view)
        host.sizingOptions = []
        host.sceneBridgingOptions = [.toolbars, .title]
        window.contentView = host
        window.setContentSize(size)
        window.alphaValue = 0
        window.ignoresMouseEvents = true
        window.center()
        window.orderFrontRegardless()
        return window
    }

    private func capture(_ window: RenderWindow, to url: URL, isSheet: Bool) throws {
        guard let frame = window.contentView?.superview, !window.contentLayoutRect.isEmpty,
              let cached = frame.bitmapImageRepForCachingDisplay(in: frame.bounds) else {
            throw CocoaError(.fileWriteUnknown)
        }
        let expected = isSheet ? (920, 1184) : (2200, 1400)
        guard frame.bounds.size == CGSize(width: expected.0 / 2, height: expected.1 / 2) else {
            throw CocoaError(.fileWriteUnknown)
        }
        let image: NSBitmapImageRep
        if cached.pixelsWide == expected.0, cached.pixelsHigh == expected.1 {
            image = cached
        } else if let doubleScale = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: expected.0,
                                                      pixelsHigh: expected.1, bitsPerSample: cached.bitsPerSample,
                                                      samplesPerPixel: cached.samplesPerPixel, hasAlpha: cached.hasAlpha,
                                                      isPlanar: cached.isPlanar, colorSpaceName: cached.colorSpaceName,
                                                      bitmapFormat: cached.bitmapFormat, bytesPerRow: 0,
                                                      bitsPerPixel: 0) {
            // An invisible window can have a 1x backing scale.
            doubleScale.size = frame.bounds.size
            image = doubleScale
        } else {
            throw CocoaError(.fileWriteUnknown)
        }
        frame.cacheDisplay(in: frame.bounds, to: image)
        guard let data = image.representation(using: .png, properties: [:]) else {
            throw CocoaError(.fileWriteUnknown)
        }
        try data.write(to: url, options: .atomic)
    }
}

final class RenderWindow: NSWindow {
    override var isKeyWindow: Bool { true }
    override var isMainWindow: Bool { true }

    override func constrainFrameRect(_ frameRect: NSRect, to screen: NSScreen?) -> NSRect { frameRect }
}
