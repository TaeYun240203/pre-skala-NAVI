import SwiftUI
import WebKit

@MainActor
struct WorkspaceWebView: UIViewRepresentable {
    let pageURL: URL
    let onMessage: (String) -> Void

    func makeCoordinator() -> Coordinator { Coordinator(onMessage: onMessage) }

    func makeUIView(context: Context) -> WKWebView {
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()
        config.setURLSchemeHandler(PanelSchemeHandler(), forURLScheme: PanelSchemeHandler.scheme)
        config.userContentController.add(context.coordinator, name: "panel")
        let view = WKWebView(frame: .zero, configuration: config)
        view.navigationDelegate = context.coordinator
        view.scrollView.isScrollEnabled = false
        view.isInspectable = true
        view.load(URLRequest(url: pageURL))
        return view
    }

    func updateUIView(_ view: WKWebView, context: Context) {}

    static func dismantleUIView(_ view: WKWebView, coordinator: Coordinator) {
        view.evaluateJavaScript("window.disconnectScreen?.()", completionHandler: nil)
        view.configuration.userContentController.removeScriptMessageHandler(forName: "panel")
    }

    @MainActor
    final class Coordinator: NSObject, WKScriptMessageHandler, WKNavigationDelegate {
        private let onMessage: (String) -> Void

        init(onMessage: @escaping (String) -> Void) {
            self.onMessage = onMessage
        }

        func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
            guard message.name == "panel", let value = message.body as? String else { return }
            onMessage(value)
        }

        func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
            onMessage("disconnected")
        }
    }
}
