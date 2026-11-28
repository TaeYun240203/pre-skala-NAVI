import SwiftUI
import WebKit

private struct AvatarPlayback: Equatable {
    let state: String
    let visible: Bool
    let reduceMotion: Bool
}

/// A local, noninteractive 3D status indicator shared by the chat clients.
struct NaviAvatar: View {
    let state: String
    @Environment(\.scenePhase) private var phase
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @StateObject private var renderer = AvatarRenderer()

    var body: some View {
        let playback = AvatarPlayback(state: state, visible: phase == .active, reduceMotion: reduceMotion)
        ZStack {
            GeometryReader { geometry in
                Rectangle().fill(.ultraThinMaterial).mask {
                    RadialGradient(
                        stops: [.init(color: .black, location: 0.30), .init(color: .clear, location: 1)],
                        center: .center, startRadius: 0,
                        endRadius: min(geometry.size.width / 1.15, geometry.size.height) * 0.48)
                    .scaleEffect(x: 1.15, y: 1)
                }
                .opacity(0.65)
            }
            WebView(renderer.page)
                .webViewContentBackground(.hidden)
                .opacity(renderer.ready ? 1 : 0)
            if !renderer.ready {
                #if os(iOS)
                CharacterBadge(placement: .hero)
                #else
                CharacterBadge(placement: .row)
                #endif
            }
        }
        .allowsHitTesting(false)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("나비, \(Self.labels[state] ?? "기본 대기")")
        .accessibilityIdentifier("chat.naviAvatar")
        .task { await renderer.run() }
        .onChange(of: playback, initial: true) { _, value in renderer.update(value) }
    }

    private static let labels = [
        "idle": "기본 대기", "listening": "듣는 중", "thinking": "생각 중", "weighing": "고민 중",
        "working": "도구 사용 중", "waiting": "응답 대기", "needs_input": "사용자에게 질문",
        "success": "완료", "error": "오류"
    ]
}

@MainActor
private final class AvatarRenderer: ObservableObject {
    @Published private(set) var ready = false
    let page: WebPage
    private var desired = AvatarPlayback(state: "idle", visible: false, reduceMotion: false)
    private var loading = false

    init() {
        var config = WebPage.Configuration()
        config.websiteDataStore = .nonPersistent()
        for name in ["three-r180.min", "avatar"] {
            if let url = Self.asset(name, "js"), let source = try? String(contentsOf: url, encoding: .utf8) {
                config.userContentController.addUserScript(
                    WKUserScript(source: source, injectionTime: .atDocumentEnd, forMainFrameOnly: true, in: .page))
            }
        }
        page = WebPage(configuration: config)
    }

    private static func asset(_ name: String, _ ext: String) -> URL? {
        Bundle.main.url(forResource: name, withExtension: ext, subdirectory: "NaviAvatarAssets")
    }

    func run() async {
        await load()
        while !Task.isCancelled {
            do {
                for try await _ in page.navigations {}
                return
            } catch WebPage.NavigationError.webContentProcessTerminated {
                ready = false
                if desired.visible { await load() }
            } catch { return }
        }
    }

    private func load() async {
        guard !loading, !ready, let html = Self.asset("index", "html"), let glb = Self.asset("navi-agent", "glb") else { return }
        loading = true
        defer { loading = false }
        do {
            let source = try String(contentsOf: html, encoding: .utf8)
            for try await event in page.load(html: source) {
                guard !Task.isCancelled else { return }
                if case .finished = event { break }
            }
            let model = try Data(contentsOf: glb, options: .mappedIfSafe)
            _ = try await page.callJavaScript("return await window.naviAvatar.load(model)",
                                              arguments: ["model": model.base64EncodedString()], contentWorld: .page)
            ready = true
            await apply()
        } catch { ready = false }
    }

    func update(_ value: AvatarPlayback) {
        desired = value
        if ready {
            Task { await apply() }
        } else if value.visible {
            Task { await load() }
        }
    }

    private func apply() async {
        do {
            _ = try await page.callJavaScript("window.naviAvatar.configure(state, active, reduceMotion)",
                                              arguments: ["state": desired.state, "active": desired.visible,
                                                          "reduceMotion": desired.reduceMotion], contentWorld: .page)
        } catch {
            ready = false
            if desired.visible { await load() }
        }
    }
}
