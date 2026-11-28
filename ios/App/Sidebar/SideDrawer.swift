import SwiftUI

@MainActor
enum SidebarPage: String, Hashable {
    case settings, proactive, profile, vault, integrations, schedules, account

    static let drawerPages: [Self] = [.settings, .profile, .integrations, .schedules, .account]

    var title: String {
        switch self {
        case .settings: return "설정"
        case .proactive: return "선톡"
        case .profile: return "개인정보"
        case .vault: return "볼트"
        case .integrations: return "연동"
        case .schedules: return "예약"
        case .account: return "계정"
        }
    }

    var symbol: String {
        switch self {
        case .settings: return "gearshape"
        case .proactive: return ""
        case .profile: return "person.text.rectangle"
        case .vault: return "key"
        case .integrations: return "link"
        case .schedules: return "calendar"
        case .account: return "person.crop.circle"
        }
    }
}

@MainActor
struct SideDrawer: View {
    let activePanel: ChatPanel?
    let onSelect: (SidebarPage) -> Void
    let onPanel: (ChatPanel) -> Void
    let onClose: () -> Void
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        Group {
            Color.black.opacity(Size.scrimOpacity)
                .ignoresSafeArea()
                .onTapGesture(perform: onClose)
                .accessibilityLabel("메뉴 닫기")
                .accessibilityAddTraits(.isButton)
                .transition(.opacity)
            drawer.transition(reduceMotion ? .opacity : .move(edge: .leading))
        }
    }

    private var drawer: some View {
        GeometryReader { geometry in
            VStack(alignment: .leading, spacing: 0) {
                HStack(spacing: Space.m) {
                    CharacterBadge(placement: .row)
                    Text("NAVI").font(.headline)
                }
                .padding(.horizontal, Space.l)
                .padding(.vertical, Space.m)
                .accessibilityElement(children: .combine)

                List {
                    ForEach(SidebarPage.drawerPages, id: \.self) { page in
                        Button {
                            onSelect(page)
                        } label: {
                            Label {
                                Text(page.title).foregroundStyle(.primary)
                            } icon: {
                                Image(systemName: page.symbol).foregroundStyle(.tint)
                            }
                        }
                        .listRowBackground(Color.clear)
                        .accessibilityIdentifier("drawer.\(page.rawValue)")
                    }
                    Section {
                        panelButton(.terminal, id: "chat.terminal")
                        panelButton(.monitor, id: "chat.monitor")
                        panelButton(.location, id: "chat.location")
                    }
                }
                .listStyle(.plain)
                .scrollContentBackground(.hidden)
            }
            .frame(width: min(geometry.size.width * Size.drawerWidthRatio, Size.drawerMaxWidth))
            .frame(maxHeight: .infinity, alignment: .top)
            .glassEffect(.regular, in: RoundedRectangle(cornerRadius: Radius.l))
            .padding(Space.s)
            .accessibilityElement(children: .contain)
            .accessibilityIdentifier("drawer")
        }
    }

    private func panelButton(_ panel: ChatPanel, id: String) -> some View {
        Button {
            onPanel(panel)
        } label: {
            Label {
                HStack {
                    Text(panel.title).foregroundStyle(.primary)
                    Spacer()
                    if activePanel == panel { Image(systemName: "checkmark").accessibilityHidden(true) }
                }
            } icon: {
                Image(systemName: panel.symbol).foregroundStyle(.tint)
            }
        }
        .listRowBackground(Color.clear)
        .accessibilityAddTraits(activePanel == panel ? .isSelected : [])
        .accessibilityIdentifier(id)
    }
}
