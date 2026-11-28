import SwiftUI
import UIKit

@MainActor
struct ChatShell: View {
    let model: AppModel
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @AppStorage("firstRunGuideShown") private var firstRunGuideShown = false
    @State private var shotGuideDismissed = false
    @State private var drawerOpen: Bool
    @State private var path: [SidebarPage] = []

    init(model: AppModel) {
        self.model = model
        _drawerOpen = State(initialValue: ShotState.current == .drawer)
        _path = State(initialValue: ShotState.current?.sidebarPath ?? [])
    }

    private var showsGuide: Bool {
        if let shot = ShotState.current { return shot == .chatFirstrun && !shotGuideDismissed }
        return !firstRunGuideShown
    }

    private var chat: ChatView {
        var chat = ChatView(model: model)
        if showsGuide { chat.dismissGuide = { closeGuide() } }
        return chat
    }

    var body: some View {
        ZStack(alignment: .leading) {
            NavigationStack(path: $path) {
                chat.navigationDestination(for: SidebarPage.self, destination: sidebar)
            }
            .overlay(alignment: .top) {
                if path.isEmpty && !drawerOpen {
                    GeometryReader { area in
                        let origin = area.frame(in: .global).minY
                        let top = max(origin, area.safeAreaInsets.top)
                        // The orthographic canvas has 30 pt of transparent space above the resting antennae.
                        let trim: CGFloat = top >= 54 ? 38 : (top > 0 ? 24 : 0)
                        NaviAvatar(state: model.chatStore.navi.state.rawValue)
                            .frame(width: 216, height: 132)
                            .frame(maxWidth: .infinity)
                            .offset(y: top - origin - trim)
                    }
                    .allowsHitTesting(false)
                }
            }
            .overlay(alignment: .topLeading) {
                if path.isEmpty && !drawerOpen {
                    GeometryReader { area in
                        ChatMenuMeter(listening: model.listening, capture: model.capture, openMenu: openDrawer)
                            .padding(.leading, Space.l)
                            .padding(.top, area.safeAreaInsets.top)
                    }
                }
            }
            if drawerOpen {
                SideDrawer(onSelect: { page in
                    withAnimation(.snappy) {
                        drawerOpen = false
                        path.append(page)
                    }
                }, onClose: { withAnimation(.snappy) { drawerOpen = false } })
            }
            if showsGuide {
                Color.clear
                    .contentShape(Rectangle())
                    .ignoresSafeArea()
                    .onTapGesture(perform: closeGuide)
                    .accessibilityHidden(true)
            }
        }
    }

    private func openDrawer() {
        withAnimation(.snappy) { drawerOpen = true }
    }

    @ViewBuilder private func sidebar(_ page: SidebarPage) -> some View {
        switch page {
        case .settings: SettingsView(model: model)
        case .proactive: ProactiveView(model: model)
        case .profile: ProfileView(model: model)
        case .vault: VaultView(model: model)
        case .integrations: IntegrationsView(model: model)
        case .schedules: SchedulesView(model: model)
        case .account: AccountView(model: model)
        }
    }

    private func closeGuide() {
        withAnimation(reduceMotion ? nil : .smooth) {
            if ShotState.current == nil { firstRunGuideShown = true }
            else { shotGuideDismissed = true }
        }
    }
}

@MainActor
struct ChatView: View {
    let model: AppModel
    var dismissGuide: (() -> Void)?
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var openPanel: ChatPanel?
    @State private var keyboardUp = false

    init(model: AppModel) {
        self.model = model
        _openPanel = State(initialValue: ShotState.current?.panel)
        _keyboardUp = State(initialValue: ShotState.current?.panelCollapsed ?? false)
    }

    private var store: ChatStore { model.chatStore }

    var body: some View {
        history
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .safeAreaBar(edge: .top) {
                if let openPanel {
                    PanelCard {
                        WorkspacePanel(panel: openPanel, api: model.workspaceAPI, collapsed: keyboardUp).id(openPanel)
                    }
                    .transition(reduceMotion ? .opacity : .move(edge: .top).combined(with: .opacity))
                }
            }
            .safeAreaBar(edge: .bottom) {
                VStack(spacing: 0) {
                    ComposerBar(store: store, listening: model.listening)
                    if let dismissGuide { FirstRunGuide(onDismiss: dismissGuide) }
                }
            }
            .toolbar {
                ToolbarItem(placement: .topBarLeading) {
                    Color.clear.frame(width: Size.hit, height: Size.hit)
                        .accessibilityHidden(true)
                        .allowsHitTesting(false)
                }
                .sharedBackgroundVisibility(.hidden)
                ToolbarItem(placement: .topBarTrailing) {
                    panelToggle(.terminal, id: "chat.terminal")
                }
                ToolbarSpacer(.fixed, placement: .topBarTrailing)
                ToolbarItem(placement: .topBarTrailing) {
                    panelToggle(.monitor, id: "chat.monitor")
                }
            }
            .navigationBarTitleDisplayMode(.inline)
            .onReceive(NotificationCenter.default.publisher(for: UIResponder.keyboardWillShowNotification)) { _ in
                setKeyboard(true)
            }
            .onReceive(NotificationCenter.default.publisher(for: UIResponder.keyboardWillHideNotification)) { _ in
                setKeyboard(false)
            }
    }

    @ViewBuilder private var history: some View {
        if store.timeline.messages.isEmpty {
            ContentUnavailableView {
                Text("아직 나눈 대화가 없어요")
            } description: {
                Text("궁금한 걸 물어보세요. 필요할 때는 NAVI가 먼저 말을 걸어요.")
            }
            .frame(maxHeight: .infinity)
        } else {
            let openReplies = store.timeline.openButtonsMessageID
            ScrollViewReader { proxy in
                ScrollView {
                    LazyVStack(spacing: Space.m) {
                        if store.hasOlder {
                            Button("이전 대화 더 보기") { Task { await store.loadOlder() } }
                                .font(.footnote)
                                .buttonStyle(.borderless)
                                .accessibilityIdentifier("chat.older")
                        }
                        ForEach(store.timeline.messages, id: \.id) { message in
                            MessageRow(
                                message: message, showsReplies: openReplies == message.id,
                                isSending: store.isSending, onReply: store.press
                            )
                            .id(message.id)
                        }
                    }
                    .padding(.horizontal, Space.l)
                    .padding(.vertical, Space.m)
                }
                .defaultScrollAnchor(.bottom)
                .scrollEdgeEffectStyle(.soft, for: .all)
                .frame(maxWidth: .infinity, maxHeight: .infinity)
                .onChange(of: store.timeline.maxID) { _, id in proxy.scrollTo(id, anchor: .bottom) }
            }
        }
    }

    private func panelToggle(_ panel: ChatPanel, id: String) -> some View {
        Toggle(isOn: Binding {
            openPanel == panel
        } set: { on in
            if on && openPanel != nil {
                openPanel = panel
            } else {
                withAnimation(.snappy) { openPanel = on ? panel : nil }
            }
        }) {
            Label(panel.title, systemImage: panel.symbol)
        }
        .toggleStyle(.button)
        .accessibilityIdentifier(id)
    }

    private func setKeyboard(_ up: Bool) {
        guard ShotState.current == nil else { return }
        withAnimation(reduceMotion ? nil : .snappy) { keyboardUp = up }
    }
}
