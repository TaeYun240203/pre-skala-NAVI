import Foundation
import SkalaCore
import Observation

@MainActor
@Observable
final class AppModel {
    let config: AppConfig
    let login: LoginStore
    let http: HTTPClient
    let backendAPI: BackendAPI
    let chatAPI: ChatAPI
    let harnessAPI: HarnessAPI
    let vaultAPI: VaultAPI?
    let workspaceAPI: WorkspaceAPI?
    let notifier: Notifier
    let capture: AudioCapture
    let listening: ListeningController
    let live: LiveActivityController
    private let location: LocationSource
    private(set) var chatStore: ChatStore
    private var started = false
    private var signingOut = false

    init() {
        config = AppConfig()
        login = LoginStore()
        http = HTTPClient(config: config, login: login)
        backendAPI = BackendAPI(http: http, base: config.backendBase)
        chatAPI = ChatAPI(http: http, base: config.chatBase)
        harnessAPI = HarnessAPI(http: http, base: config.harnessBase)
        if let base = config.vaultBase {
            vaultAPI = VaultAPI(http: http, base: base)
        } else {
            vaultAPI = nil
        }
        if let base = config.workspaceBase {
            workspaceAPI = WorkspaceAPI(http: http, base: base)
        } else {
            workspaceAPI = nil
        }
        notifier = Notifier()
        let caches = FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask)[0]
        let spool = AudioSpool(directory: caches.appending(path: "spool", directoryHint: .isDirectory))
        spool.reset()
        capture = AudioCapture()
        location = LocationSource()
        listening = ListeningController(spool: spool, capture: capture, location: location,
                                        config: config, login: login)
        let live = LiveActivityController(listening: listening, capture: capture)
        self.live = live
        login.backend = backendAPI
        chatStore = ChatStore(api: chatAPI, http: http, config: config, notifier: notifier)
        listening.onListeningChanged = { [weak live] in
            if ShotState.current == nil || ShotState.current == .liveIsland {
                live?.listeningChanged()
            }
        }
        live.endLeftovers()
        http.onUnauthorized = { [weak self] in self?.handleUnauthorized() }
        login.onSignedIn = { [weak self] in self?.requestSeat() }
        if ShotState.current == nil { requestSeat() }
    }

    func requestSeat() {
        guard login.isSignedIn, !signingOut, let workspaceAPI else { return }
        Task {
            let outcome = await workspaceAPI.requestSeat()
            switch outcome {
            case .created, .replaced: break
            default: print("[workspace] seat request failed: \(outcome)")
            }
        }
    }

    func start() async {
        guard login.isSignedIn, !started else { return }
        started = true
        let activeStore = chatStore
        await activeStore.loadLatest()
        guard chatStore === activeStore, !Task.isCancelled, !signingOut else { return }
        activeStore.connect()
        await notifier.requestPermission()
        guard chatStore === activeStore, !Task.isCancelled, !signingOut else { return }
        await capture.requestPermission()
        guard chatStore === activeStore, !Task.isCancelled, !signingOut else { return }
        location.requestPermission()
        listening.start()
        live.start()
    }

    func sceneBecameActive() {
        notifier.isForeground = true
        requestSeat()
        if started, !signingOut {
            listening.ensureRunning()
            chatStore.refreshNow()
        }
        live.sceneBecameActive()
    }

    func sceneLeftActive() {
        notifier.isForeground = false
        live.sceneLeftActive()
    }

    func signOut() async {
        guard login.isSignedIn, !signingOut else { return }
        signingOut = true
        let activeStore = chatStore
        live.stop()
        listening.shutdown()
        activeStore.disconnect()
        try? await backendAPI.logout()
        if activeStore === chatStore { clearLogin() }
    }

    func handleUnauthorized() {
        live.stop()
        listening.shutdown()
        chatStore.disconnect()
        clearLogin()
    }

    private func clearLogin() {
        chatStore = ChatStore(api: chatAPI, http: http, config: config, notifier: notifier)
        login.clear()
        started = false
        signingOut = false
    }
}
