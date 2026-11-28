import AppKit

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate {
    let model: AppModel

    override init() {
        signal(SIGPIPE, SIG_IGN)
        model = AppModel()
        super.init()
        AppMain.previewState?.apply(to: model)
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        log("app", model.config.startupMessage)
        for name in Symbols.missing() { log("symbols", "missing \(name)") }
    }

    func applicationDidBecomeActive(_ notification: Notification) {
        model.appBecameActive()
    }

    func applicationWillTerminate(_ notification: Notification) {
        model.shutdown()
    }
}
