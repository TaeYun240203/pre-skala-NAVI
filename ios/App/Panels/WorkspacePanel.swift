import SkalaCore
import SwiftUI

@MainActor
struct WorkspacePanel: View {
    let panel: ChatPanel
    let api: WorkspaceAPI?
    let collapsed: Bool
    @State private var link: PanelLink
    @State private var socket: TerminalSocket?
    @State private var terminal = TerminalBuffer()
    @State private var inputReady = false
    @FocusState private var inputFocused: Bool

    private var canInput: Bool { panel == .terminal && state == .connected && link.interactive && inputReady }

    init(panel: ChatPanel, api: WorkspaceAPI?, collapsed: Bool) {
        self.panel = panel
        self.api = api
        self.collapsed = collapsed
        _link = State(initialValue: PanelLink(panel: panel, api: api))
    }

    private var shot: ShotState? { ShotState.current }
    private var state: PanelState { shot?.panelState ?? link.state }
    private var stopReason: TicketStopReason? { shot?.panelState == .stopped ? .notFound : link.stopReason }

    var body: some View {
        VStack(spacing: collapsed ? 0 : Space.s) {
            PanelScreenBox(panel: panel, state: state, stopReason: stopReason, onRetryNow: {
                if shot == nil { link.retryNow() }
            }, onRetry: {
                if shot == nil { link.retry() }
            }) {
                content
            }
            .frame(height: collapsed ? (inputFocused ? 96 : 0) : nil)
            .clipped()
            .accessibilityHidden(collapsed && !inputFocused)
            if canInput && (!collapsed || inputFocused) {
                TerminalInputBar(focused: $inputFocused) { data in
                    guard canInput else { return false }
                    return socket?.sendInput(data) ?? false
                }
                .id(link.attempt)
            }
            PanelStatusLine(dot: state.dot, text: (canInput || (panel == .monitor && state == .connected)) ? "연결됨 · 입력 가능" : state.status)
        }
        .onAppear {
            guard shot == nil else { return }
            if link.isDisposed { link = PanelLink(panel: panel, api: api) }
            link.start()
        }
        .onDisappear {
            socket?.close()
            socket = nil
            link.stop()
            inputReady = false
            terminal.reset()
        }
        .onChange(of: link.attempt) { _, attempt in
            if panel == .terminal, shot == nil { startTerminal(attempt: attempt) }
        }
        .onChange(of: link.state) { _, state in
            if state == .waiting || state == .stopped {
                inputReady = false
                socket?.close()
                socket = nil
            }
        }
    }

    @ViewBuilder private var content: some View {
        switch panel {
        case .monitor:
            if shot != nil, state == .connected {
                VStack(spacing: Space.s) {
                    Image(systemName: "macwindow").font(.largeTitle)
                    Text("원격 화면").font(.footnote)
                }
                .foregroundStyle(.secondary)
            } else if let url = pageURL {
                let current = link
                let attempt = current.attempt
                WorkspaceWebView(pageURL: url) { [weak current] message in
                    if message == "connected" { current?.opened(attempt: attempt) }
                    if message == "disconnected" { current?.lost(attempt: attempt) }
                }
                .id(attempt)
            } else {
                Color.clear
            }
        case .terminal:
            TerminalLog(text: shot?.terminalText ?? terminal.text, startsScrolledUp: shot == .panelTerminalScrolled)
        case .location:
            EmptyView()
        }
    }

    private var pageURL: URL? {
        guard shot == nil, let address = link.socketURL else { return nil }
        var page = URLComponents()
        page.scheme = PanelSchemeHandler.scheme
        page.host = "local"
        page.path = "/screen.html"
        page.queryItems = [URLQueryItem(name: "url", value: address.absoluteString)]
        return page.url
    }

    private func startTerminal(attempt: Int) {
        socket?.close()
        socket = nil
        inputReady = false
        terminal.reset()
        guard attempt > 0, let address = link.socketURL else { return }
        let current = link
        let newSocket = TerminalSocket(url: address)
        newSocket.onOpen = { [weak current] in current?.opened(attempt: attempt) }
        newSocket.onClosed = { [weak current] in current?.lost(attempt: attempt) }
        newSocket.onIncoming = { [weak current] frame in
            guard let current, !current.isDisposed, current.attempt == attempt else { return }
            switch frame {
            case let .ready(enabled): inputReady = enabled
            case let .output(data): terminal.append(data)
            case .reset: terminal.reset()
            case .other: break
            }
        }
        socket = newSocket
        newSocket.connect()
    }
}
