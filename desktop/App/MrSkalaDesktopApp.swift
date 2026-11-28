import SwiftUI

struct MrSkalaDesktopApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var delegate

    var body: some Scene {
        Window("mr.skala", id: "main") {
            let model = delegate.model
            Group {
                if model.login.isSignedIn {
                    MainView(model: model)
                } else {
                    LoginView(login: model.login)
                }
            }
            .onChange(of: model.login.isSignedIn, initial: true) { _, signedIn in
                if signedIn { model.start() }
            }
        }
        .defaultSize(width: Size.macWindow.width, height: Size.macWindow.height)
    }
}
