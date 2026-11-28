import SwiftUI
import WebKit

/// A local, noninteractive 3D status indicator shared by the chat clients.
struct NaviAvatar: View {
    let state: String
    @Environment(\.scenePhase) private var phase
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var ready = false

    var body: some View {
        ZStack {
            AvatarCanvas(state: state, active: phase == .active, reduceMotion: reduceMotion, ready: $ready)
                .opacity(ready ? 1 : 0)
            if !ready { CharacterBadge(placement: .row) }
        }
        .allowsHitTesting(false)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("나비, \(Self.labels[state] ?? "기본 대기")")
        .accessibilityIdentifier("chat.naviAvatar")
    }

    private static let labels = [
        "idle": "기본 대기", "listening": "듣는 중", "thinking": "생각 중", "weighing": "고민 중",
        "working": "도구 사용 중", "waiting": "응답 대기", "needs_input": "사용자에게 질문",
        "success": "완료", "error": "오류"
    ]
}

#if os(macOS)
private typealias NativeView = NSViewRepresentable
#else
private typealias NativeView = UIViewRepresentable
#endif

@MainActor
private struct AvatarCanvas: NativeView {
    let state: String
    let active: Bool
    let reduceMotion: Bool
    @Binding var ready: Bool

    func makeCoordinator() -> Coordinator { Coordinator(ready: $ready) }

    private func makeWebView(_ context: Context) -> WKWebView {
        let configuration = WKWebViewConfiguration()
        configuration.websiteDataStore = .nonPersistent()
        let view = WKWebView(frame: .zero, configuration: configuration)
        view.navigationDelegate = context.coordinator
        view.underPageBackgroundColor = .clear
        #if os(iOS)
        view.isOpaque = false
        view.backgroundColor = .clear
        view.scrollView.isScrollEnabled = false
        view.scrollView.backgroundColor = .clear
        #endif
        if let url = Bundle.main.url(forResource: "index", withExtension: "html", subdirectory: "NaviAvatarAssets") {
            view.loadFileURL(url, allowingReadAccessTo: url.deletingLastPathComponent())
        }
        return view
    }

    #if os(macOS)
    func makeNSView(context: Context) -> WKWebView { makeWebView(context) }
    func updateNSView(_ view: WKWebView, context: Context) {
        context.coordinator.update(view, state, active, reduceMotion)
    }
    #else
    func makeUIView(context: Context) -> WKWebView { makeWebView(context) }
    func updateUIView(_ view: WKWebView, context: Context) {
        context.coordinator.update(view, state, active, reduceMotion)
    }
    #endif

    final class Coordinator: NSObject, WKNavigationDelegate {
        struct Playback: Equatable {
            var state = "idle"
            var active = false
            var reduceMotion = false
        }
        private let ready: Binding<Bool>
        private var desired = Playback()
        private var sent: Playback?
        private var documentLoaded = false

        init(ready: Binding<Bool>) { self.ready = ready }

        func update(_ view: WKWebView, _ state: String, _ active: Bool, _ reduceMotion: Bool) {
            desired = Playback(state: state, active: active, reduceMotion: reduceMotion)
            apply(to: view)
        }

        private func apply(to view: WKWebView) {
            guard documentLoaded, sent != desired else { return }
            sent = desired
            view.callAsyncJavaScript(
                "window.naviAvatar.configure(state, active, reduceMotion)",
                arguments: ["state": desired.state, "active": desired.active, "reduceMotion": desired.reduceMotion],
                in: nil, in: .page, completionHandler: nil
            )
        }

        func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
            guard let url = Bundle.main.url(forResource: "navi-agent", withExtension: "glb", subdirectory: "NaviAvatarAssets"),
                  let model = try? Data(contentsOf: url, options: .mappedIfSafe) else { return }
            documentLoaded = true
            apply(to: webView)
            webView.callAsyncJavaScript(
                "return await window.naviAvatar.load(model)",
                arguments: ["model": model.base64EncodedString()],
                in: nil, in: .page
            ) { [weak self] result in
                if case .success = result { self?.ready.wrappedValue = true }
            }
        }

        func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
            ready.wrappedValue = false
            documentLoaded = false
            sent = nil
            webView.reload()
        }
    }
}
