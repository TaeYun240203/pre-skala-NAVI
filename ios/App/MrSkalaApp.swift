import GoogleSignIn
import SwiftUI

@main
@MainActor
struct MrSkalaApp: App {
    @UIApplicationDelegateAdaptor(AppDelegate.self) private var appDelegate
    @Environment(\.scenePhase) private var scenePhase
    @State private var model: AppModel

    init() {
        let model = AppModel()
        ShotState.apply(to: model)
        _model = State(initialValue: model)
    }

    var body: some Scene {
        WindowGroup {
            Group {
                if ShotState.current?.showsChat ?? model.login.isSignedIn {
                    ChatShell(model: model)
                } else {
                    LoginView(store: model.login)
                }
            }
            .onOpenURL { GIDSignIn.sharedInstance.handle($0) }
            .sheet(isPresented: Binding(
                get: { ShotState.current == nil && model.login.signupProfileField != nil },
                set: { _ in }
            )) {
                if let userId = model.login.userId, let field = model.login.signupProfileField {
                    SignupProfilePrompt(model: model, userId: userId, field: field)
                        .id(field)
                }
            }
            .task(id: model.login.isSignedIn && model.login.signupProfileField == nil) {
                if ShotState.current == .liveIsland {
                    model.live.sceneBecameActive()
                } else if ShotState.current == nil, model.login.isSignedIn, model.login.signupProfileField == nil {
                    await model.start()
                }
            }
            .onChange(of: scenePhase) { previous, current in
                guard ShotState.current == nil else { return }
                if current == .active {
                    model.sceneBecameActive()
                } else if previous == .active {
                    model.sceneLeftActive()
                }
            }
        }
    }
}
