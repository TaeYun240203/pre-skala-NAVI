import DeskCore
import SwiftUI

struct SidebarView: View {
    let model: AppModel

    var body: some View {
        List {
            HStack(spacing: Space.m) {
                CharacterBadge(placement: .card)
                Text("mr.skala").font(.headline)
            }
            .padding(.vertical, Space.s)

            Section {
                ForEach(SidebarItem.allCases) { item in
                    Button {
                        model.sheet = item
                    } label: {
                        Label(item.title, systemImage: item.symbol)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .accessibilityIdentifier("sidebar.\(item.rawValue)")
                }
            }

            Section {
                panelButton(.terminal, title: "터미널", symbol: Symbols.terminal, id: "chat.terminal")
                panelButton(.screen, title: "워크스페이스 화면", symbol: Symbols.display, id: "chat.monitor")
            }
        }
        .listStyle(.sidebar)
        .safeAreaInset(edge: .bottom, spacing: 0) {
            VStack(spacing: 0) {
                Divider()
                HStack(spacing: Space.s) {
                    ConnectionDot(state: model.executor.isConnected ? .connected : .inactive)
                    Text(model.executor.isConnected ? "내 컴퓨터 연결됨" : "내 컴퓨터 끊김")
                        .font(.subheadline)
                        .foregroundStyle(.secondary)
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.horizontal, Space.l)
                .padding(.vertical, Space.m)
            }
            .accessibilityElement(children: .combine)
            .accessibilityIdentifier("sidebar.executor")
        }
    }

    private func panelButton(_ tab: PanelTab, title: String, symbol: String, id: String) -> some View {
        let selected = model.panel.isOpen && model.panel.tab == tab

        return Button {
            model.pressPanel(tab)
        } label: {
            HStack {
                Label(title, systemImage: symbol)
                Spacer(minLength: Space.xs)
                if selected {
                    Image(systemName: "checkmark")
                        .foregroundStyle(.tint)
                        .accessibilityHidden(true)
                }
            }
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(selected ? .isSelected : [])
        .accessibilityIdentifier(id)
    }
}

extension SidebarItem {
    var title: String {
        switch self {
        case .settings: "설정"
        case .profile: "개인정보"
        case .integrations: "연동"
        case .schedules: "예약"
        case .account: "계정"
        }
    }

    @MainActor var symbol: String {
        switch self {
        case .settings: Symbols.settings
        case .profile: Symbols.profile
        case .integrations: Symbols.integrations
        case .schedules: Symbols.schedules
        case .account: Symbols.account
        }
    }
}
