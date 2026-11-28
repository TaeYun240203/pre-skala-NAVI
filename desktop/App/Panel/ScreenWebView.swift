import SwiftUI
import WebKit

struct ScreenWebView: NSViewRepresentable {
    let pageURL: URL?
    let attempt: Int
    let model: ScreenModel

    func makeCoordinator() -> Coordinator { Coordinator(model: model, attempt: attempt) }

    func makeNSView(context: Context) -> WKWebView {
        let configuration = WKWebViewConfiguration()
        configuration.websiteDataStore = .nonPersistent()
        configuration.setURLSchemeHandler(ScreenSchemeHandler(), forURLScheme: "mrskala-desktop")
        configuration.userContentController.add(context.coordinator, name: "screen")
        let view = WKWebView(frame: .zero, configuration: configuration)
        view.navigationDelegate = context.coordinator
        if let pageURL { view.load(URLRequest(url: pageURL)) }
        return view
    }

    func updateNSView(_ nsView: WKWebView, context: Context) {}

    static func dismantleNSView(_ view: WKWebView, coordinator: Coordinator) {
        view.navigationDelegate = nil
        view.stopLoading()
        view.configuration.userContentController.removeScriptMessageHandler(forName: "screen")
    }

    @MainActor
    final class Coordinator: NSObject, WKScriptMessageHandler, WKNavigationDelegate {
        private weak var model: ScreenModel?
        private let attempt: Int

        init(model: ScreenModel, attempt: Int) {
            self.model = model
            self.attempt = attempt
        }

        func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
            guard message.name == "screen", let body = message.body as? String else { return }
            model?.receive(body, attempt: attempt)
        }

        func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
            model?.loadFailed(attempt: attempt)
        }

        func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
            model?.loadFailed(attempt: attempt)
        }

        func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
            model?.processTerminated(attempt: attempt)
        }
    }
}
