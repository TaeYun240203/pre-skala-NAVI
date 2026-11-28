import SkalaCore
import SwiftUI

@MainActor
struct WorkspacePanel: View {
    let panel: ChatPanel
    let api: WorkspaceAPI?
    let collapsed: Bool
    @State private var link: PanelLink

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
            .frame(height: collapsed ? 0 : nil)
            .clipped()
            .accessibilityHidden(collapsed)
            PanelStatusLine(dot: state.dot, text: state == .connected ? "연결됨 · 입력 가능" : state.status)
        }
        .onAppear {
            guard shot == nil else { return }
            if link.isDisposed { link = PanelLink(panel: panel, api: api) }
            link.start()
        }
        .onDisappear {
            link.stop()
        }
    }

    @ViewBuilder private var content: some View {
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
}
