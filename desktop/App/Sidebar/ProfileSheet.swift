import SkalaCore
import SwiftUI

struct ProfileSheet: View {
    let model: AppModel
    @State private var items: [VaultItem] = []

    var body: some View {
        switch model.profilePage {
        case .profile:
            MacSheetView(title: "개인정보") { ProfileView(model: model, preview: model.previewData?.profile) }
        case .vault:
            MacSheetView(title: "볼트", back: ("개인정보", { model.profilePage = .profile })) {
                VaultView(model: model, items: $items, preview: model.previewData?.vault)
            }
        case .vaultAdd:
            VaultAddView(model: model, existing: items, preview: model.previewData?.vaultForm)
        }
    }
}
