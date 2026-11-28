import DeskCore
import SwiftUI

struct RightPanelView: View {
    let model: AppModel

    var body: some View {
        VStack(spacing: Space.m) {
            HStack(spacing: Space.s) {
                Picker("패널", selection: Binding(get: { model.panel.tab }, set: model.selectPanelTab)) {
                    Text("화면").tag(PanelTab.screen)
                    Text("터미널").tag(PanelTab.terminal)
                }
                .pickerStyle(.segmented)
                .labelsHidden()
                .fixedSize()
                .accessibilityIdentifier("panel.tabs")
                Spacer(minLength: Space.s)
                Button(action: model.closePanel) { Label("패널 닫기", systemImage: Symbols.close) }
                    .labelStyle(.iconOnly)
                    .buttonStyle(.borderless)
                    .accessibilityIdentifier("panel.close")
            }
            switch model.panel.tab {
            case .screen: ScreenTabView(model: model.screen)
            case .terminal: TerminalTabView(model: model.terminal)
            }
            Spacer(minLength: 0)
        }
        .padding(Space.l)
    }
}
