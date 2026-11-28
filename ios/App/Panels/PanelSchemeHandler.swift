import WebKit

@MainActor
final class PanelSchemeHandler: NSObject, WKURLSchemeHandler {
    static let scheme = "mrskala-panel"
    private static let directory = "WebPanel"

    func webView(_ webView: WKWebView, start task: any WKURLSchemeTask) {
        guard let url = task.request.url, url.host == "local",
              let root = Bundle.main.url(forResource: Self.directory, withExtension: nil) else {
            task.didFailWithError(URLError(.fileDoesNotExist))
            return
        }
        let components = url.pathComponents.dropFirst()
        guard !components.isEmpty, !components.contains(".."), !components.contains(".") else {
            task.didFailWithError(URLError(.fileDoesNotExist))
            return
        }
        let file = components.reduce(root) { $0.appending(component: $1) }
        guard let data = try? Data(contentsOf: file) else {
            task.didFailWithError(URLError(.fileDoesNotExist))
            return
        }
        let mime: String
        switch file.pathExtension.lowercased() {
        case "html": mime = "text/html"
        case "js", "mjs": mime = "text/javascript"
        default: mime = "application/octet-stream"
        }
        task.didReceive(URLResponse(url: url, mimeType: mime, expectedContentLength: data.count,
                                    textEncodingName: mime.hasPrefix("text/") ? "utf-8" : nil))
        task.didReceive(data)
        task.didFinish()
    }

    func webView(_ webView: WKWebView, stop task: any WKURLSchemeTask) {}
}
