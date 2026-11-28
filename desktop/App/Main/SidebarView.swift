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
