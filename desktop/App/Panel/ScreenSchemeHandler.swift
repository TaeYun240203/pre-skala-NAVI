import Foundation
import WebKit

@MainActor
final class ScreenSchemeHandler: NSObject, WKURLSchemeHandler {
    func webView(_ webView: WKWebView, start urlSchemeTask: WKURLSchemeTask) {
        guard let url = urlSchemeTask.request.url, url.host == "app",
              let resources = Bundle.main.resourceURL else {
            urlSchemeTask.didFailWithError(URLError(.fileDoesNotExist))
            return
        }
        let parts = url.path.split(separator: "/")
        let root = resources.appending(path: "web").resolvingSymlinksInPath()
        let file = root.appending(path: parts.joined(separator: "/")).resolvingSymlinksInPath()
        guard !parts.contains(".."), file.path.hasPrefix(root.path + "/"),
              let data = try? Data(contentsOf: file) else {
            urlSchemeTask.didFailWithError(URLError(.fileDoesNotExist))
            return
        }
        let mime: String
        let encoding: String?
        switch file.pathExtension {
        case "html": (mime, encoding) = ("text/html", "utf-8")
        case "js": (mime, encoding) = ("text/javascript", "utf-8")
        default: (mime, encoding) = ("application/octet-stream", nil)
        }
        let response = URLResponse(url: url, mimeType: mime, expectedContentLength: data.count, textEncodingName: encoding)
        urlSchemeTask.didReceive(response)
        urlSchemeTask.didReceive(data)
        urlSchemeTask.didFinish()
    }

    func webView(_ webView: WKWebView, stop urlSchemeTask: WKURLSchemeTask) {}
}
