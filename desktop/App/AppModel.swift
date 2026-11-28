import DeskCore
import Foundation
import Observation
import SwiftUI

enum SidebarItem: String, CaseIterable, Identifiable {
    case settings, profile, integrations, schedules, account

    var id: String { rawValue }
}

enum ProfilePage {
    case profile, vault, vaultAdd
}

@MainActor
@Observable
final class AppModel {
    let config: AppConfig
    let login: LoginStore
    let http: HTTPClient
    let backend: BackendAPI
    let chatAPI: ChatAPI
    let harness: HarnessAPI
    let vault: VaultAPI
    let workspace: WorkspaceAPI
    let screen: ScreenModel
    let terminal: TerminalModel
    private(set) var executor: ExecutorController!
    var panel: PanelState
    var chat: ChatStore
    var sheet: SidebarItem? {
        didSet {
            if sheet == nil || sheet == .profile { profilePage = .profile }
        }
    }
    var profilePage: ProfilePage = .profile
    var isPreview = false
    var previewData: PreviewData?

    private var startTask: Task<Void, Never>?
    private var started = false
    private var signingOut = false

    init() {
        let config = AppConfig()
        let login = LoginStore()
        let http = HTTPClient(config: config, login: login)
        let backend = BackendAPI(client: http, config: config)
        let chatAPI = ChatAPI(client: http, config: config)
        self.config = config
        self.login = login
        self.http = http
        self.backend = backend
        self.chatAPI = chatAPI
        harness = HarnessAPI(client: http, config: config)
        vault = VaultAPI(client: http, config: config)
        let workspace = WorkspaceAPI(client: http, config: config)
        self.workspace = workspace
        screen = ScreenModel(config: config, api: workspace)
        terminal = TerminalModel(config: config, api: workspace)
        let defaults = UserDefaults.standard
        let tab = defaults.string(forKey: "panel.tab").flatMap(PanelTab.init(rawValue:)) ?? .screen
        panel = PanelState(isOpen: defaults.bool(forKey: "panel.isOpen"), tab: tab)
        login.backend = backend
        chat = ChatStore(api: chatAPI)
        http.onUnauthorized = { [weak self] in self?.handleUnauthorized() }
        login.onSignedIn = { [weak self] in self?.requestSeat() }
        executor = ExecutorController(config: config, anchor: { [weak self] in self?.chat.timeline.maxID ?? 0 },
                                      signedIn: { [weak self] in self?.login.isSignedIn == true })
    }

    func start() {
        guard !isPreview, !started, !signingOut, login.isSignedIn, let userId = login.userId else { return }
        started = true
        log("login", "signed in user=\(userId)")
        startTask = Task { [weak self, chat] in
            await chat.loadLatest()
            guard !Task.isCancelled, let self else { return }
            chat.connect()
            if let accessToken = login.accessToken { executor.start(accessToken) }
        }
        updatePanelConnections()
    }

    func appBecameActive() {
        requestSeat()
        if !isPreview && login.isSignedIn && started && !signingOut { chat.refreshNow() }
    }

    func requestSeat() {
        guard !isPreview, !signingOut, login.isSignedIn, config.workspaceSeatURL != nil else { return }
        Task { [workspace] in
            let outcome = await workspace.requestSeat()
            switch outcome {
            case .created, .replaced: break
            default: log("workspace", "seat request failed: \(outcome)")
            }
        }
    }

    func pressPanel(_ tab: PanelTab) { changePanel { $0.press(tab) } }
    func selectPanelTab(_ tab: PanelTab) { changePanel { $0.select(tab) } }
    func closePanel() { changePanel { $0.close() } }
    func setPanelOpen(_ open: Bool) { changePanel { $0.setOpen(open) } }

    private func changePanel(_ update: (inout PanelState) -> Void) {
        withAnimation(.snappy) { update(&panel) }
        guard !isPreview else { return }
        UserDefaults.standard.set(panel.isOpen, forKey: "panel.isOpen")
        UserDefaults.standard.set(panel.tab.rawValue, forKey: "panel.tab")
        updatePanelConnections()
    }

    private func updatePanelConnections() {
        if login.isSignedIn && panel.showsScreen {
            terminal.setActive(false)
            screen.setActive(true)
        } else {
            screen.setActive(false)
            terminal.setActive(login.isSignedIn && panel.showsTerminal)
        }
    }

    func signOut() async {
        guard !isPreview, !signingOut else { return }
        signingOut = true
        stopChat()
        try? await backend.logout()
        clearSession()
        signingOut = false
    }

    func handleUnauthorized() {
        guard !signingOut, login.isSignedIn else { return }
        stopChat()
        clearSession()
    }

    private func stopChat() {
        executor.stop()
        executor.reset()
        screen.setActive(false)
        terminal.setActive(false)
        startTask?.cancel()
        startTask = nil
        chat.disconnect()
    }

    func shutdown() { executor.stop() }

    private func clearSession() {
        sheet = nil
        chat = ChatStore(api: chatAPI)
        login.clear()
        started = false
    }
}
