import SwiftUI
import UIKit

@MainActor
struct ChatShell: View {
    let model: AppModel
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @AppStorage private var firstRunGuideShown: Bool
    @State private var shotGuideDismissed = false
    @State private var drawerOpen: Bool
    @State private var openPanel: ChatPanel?
    @State private var path: [SidebarPage] = []

    init(model: AppModel) {
        self.model = model
        _firstRunGuideShown = AppStorage(wrappedValue: false, "introGuideShown.\(model.login.userId ?? "")")
        _openPanel = State(initialValue: ShotState.current?.panel)
        _drawerOpen = State(initialValue: ShotState.current == .drawer)
        _path = State(initialValue: ShotState.current?.sidebarPath ?? [])
    }

    private var showsGuide: Bool {
        if let shot = ShotState.current { return shot == .chatFirstrun && !shotGuideDismissed }
        return !firstRunGuideShown && !hasUserMessage
    }

    private var hasUserMessage: Bool {
        model.chatStore.timeline.messages.contains { $0.role == "user" }
    }

    private var chat: ChatView {
        var chat = ChatView(model: model, onMenu: openDrawer, openPanel: openPanel,
                            canSwipeToOpenMenu: path.isEmpty && !drawerOpen, onClosePanel: closePanel)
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
            if drawerOpen { drawer }
        }
        .overlay(alignment: .topTrailing) {
            if path.isEmpty && !drawerOpen {
                ListenControls(listening: model.listening)
                    .padding(.top, Space.xs)
                    .padding(.trailing, Space.l)
            }
        }
        .onChange(of: hasUserMessage, initial: true) { _, hasMessage in
            if hasMessage && ShotState.current == nil && !firstRunGuideShown { closeGuide() }
        }
        .onChange(of: model.chatStore.panelRequest?.id) {
            guard let wire = model.chatStore.panelRequest?.panel, let panel = ChatPanel(wire: wire) else { return }
            withAnimation(.snappy) { openPanel = panel }
        }
    }

    private var drawer: SideDrawer {
        SideDrawer(activePanel: openPanel, onSelect: { page in
            withAnimation(.snappy) {
                drawerOpen = false
                path.append(page)
            }
        }, onPanel: { panel in
            withAnimation(.snappy) {
                drawerOpen = false
                openPanel = openPanel == panel ? nil : panel
            }
        }, onClose: { withAnimation(.snappy) { drawerOpen = false } })
    }

    private func openDrawer() {
        withAnimation(.snappy) { drawerOpen = true }
    }

    private func closePanel() {
        withAnimation(reduceMotion ? nil : .snappy) { openPanel = nil }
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
    let onMenu: () -> Void
    var dismissGuide: (() -> Void)?
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    let openPanel: ChatPanel?
    let canSwipeToOpenMenu: Bool
    let onClosePanel: () -> Void
    @State private var keyboardUp = false
    @State private var keyboardShown = false
    @AppStorage private var ignoredReplies: String

    init(model: AppModel, onMenu: @escaping () -> Void, openPanel: ChatPanel?,
         canSwipeToOpenMenu: Bool, onClosePanel: @escaping () -> Void) {
        self.model = model
        self.onMenu = onMenu
        self.openPanel = openPanel
        self.canSwipeToOpenMenu = canSwipeToOpenMenu
        self.onClosePanel = onClosePanel
        _keyboardUp = State(initialValue: ShotState.current?.panelCollapsed ?? false)
        _ignoredReplies = AppStorage(wrappedValue: "", "ignoredReplies.\(model.login.userId ?? "")")
    }

    private var store: ChatStore { model.chatStore }

    private var ignoredReplyIDs: Set<Int> {
        Set(ignoredReplies.split(separator: ",").compactMap { Int($0) })
    }

    private func ignoreReplies(of id: Int) {
        ignoredReplies = ignoredReplyIDs.union([id]).sorted().map(String.init).joined(separator: ",")
    }

    var body: some View {
        let listenControls = ListenControls(listening: model.listening)
        history
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .contentShape(Rectangle())
            .gesture(TapGesture().onEnded(onClosePanel), isEnabled: openPanel != nil)
            .simultaneousGesture(TapGesture().onEnded(dismissKeyboard), isEnabled: keyboardShown)
            .safeAreaBar(edge: .top) {
                VStack(spacing: 0) {
                    listenControls.statusNote.padding(.horizontal, Space.l)
                    if let openPanel {
                        PanelCard {
                            switch openPanel {
                            case .location:
                                LocationPanel(api: model.harnessAPI, permission: model.listening.locationPermission,
                                              collapsed: keyboardUp)
                            case .stock:
                                StockPanel(api: model.harnessAPI, collapsed: keyboardUp, refresh: store.panelRequest?.id)
                            case .monitor:
                                WorkspacePanel(panel: openPanel, api: model.workspaceAPI, collapsed: keyboardUp).id(openPanel)
                            }
                        }
                        .transition(reduceMotion ? .opacity : .move(edge: .top).combined(with: .opacity))
                    }
                }
            }
            .safeAreaBar(edge: .bottom) {
                VStack(spacing: 0) {
                    if model.listening.isRecording {
                        MicWaveform(capture: model.capture)
                            .frame(maxWidth: .infinity)
                            .padding(.vertical, Space.xs)
                    }
                    ComposerBar(store: store)
                    if let dismissGuide { FirstRunGuide(onDismiss: dismissGuide) }
                }
            }
            .gesture(DrawerEdgeSwipe(isEnabled: canSwipeToOpenMenu, openMenu: onMenu))
            .alert("대화를 모두 지울까요?", isPresented: Binding(get: { store.confirmingClear },
                                                           set: { store.confirmingClear = $0 })) {
                Button("지우기", role: .destructive) { Task { await store.clearHistory() } }
                Button("취소", role: .cancel) {}
            } message: {
                Text("지금까지 나눈 채팅이 모든 기기에서 지워져요. NAVI의 기억과 알람은 그대로예요.")
            }
            .toolbar {
                ToolbarItem(placement: .topBarLeading) {
                    ChatMenuButton(openMenu: onMenu)
                }
                .sharedBackgroundVisibility(.hidden)
            }
            .navigationBarTitleDisplayMode(.inline)
            .onReceive(NotificationCenter.default.publisher(for: UIResponder.keyboardWillShowNotification)) { _ in
                keyboardShown = true
                setKeyboard(true)
            }
            .onReceive(NotificationCenter.default.publisher(for: UIResponder.keyboardWillHideNotification)) { _ in
                keyboardShown = false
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
            let openReplies = store.timeline.openButtonsMessageIDs.subtracting(ignoredReplyIDs)
            ScrollViewReader { proxy in
                ScrollView {
                    LazyVStack(spacing: Space.m) {
                        if store.hasOlder {
                            Button("이전 대화 더 보기") { Task { await store.loadOlder() } }
                                .font(.footnote)
                                .buttonStyle(.borderless)
                                .accessibilityIdentifier("chat.older")
                        }
                        let messages = store.timeline.messages
                        ForEach(Array(messages.enumerated()), id: \.element.id) { index, message in
                            if let day = DayDivider.startDay(of: messages, at: index) {
                                DayDivider(date: day)
                            }
                            MessageRow(
                                message: message, showsTime: MessageRow.showsTime(in: messages, at: index),
                                showsReplies: openReplies.contains(message.id),
                                isSending: store.isSending, onReply: { store.press($0, replyTo: message.id) },
                                onIgnore: { ignoreReplies(of: message.id) }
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

    private func setKeyboard(_ up: Bool) {
        guard ShotState.current == nil else { return }
        withAnimation(reduceMotion ? nil : .snappy) { keyboardUp = up }
    }

    private func dismissKeyboard() {
        UIApplication.shared.sendAction(#selector(UIResponder.resignFirstResponder), to: nil, from: nil, for: nil)
    }
}

private struct DrawerEdgeSwipe: UIGestureRecognizerRepresentable {
    let isEnabled: Bool
    let openMenu: () -> Void

    func makeCoordinator(converter: CoordinateSpaceConverter) -> Coordinator { Coordinator() }

    func makeUIGestureRecognizer(context: Context) -> UIScreenEdgePanGestureRecognizer {
        let recognizer = UIScreenEdgePanGestureRecognizer()
        recognizer.edges = .left
        recognizer.cancelsTouchesInView = false
        recognizer.delegate = context.coordinator
        recognizer.isEnabled = isEnabled
        return recognizer
    }

    func updateUIGestureRecognizer(_ recognizer: UIScreenEdgePanGestureRecognizer, context: Context) {
        recognizer.isEnabled = isEnabled
    }

    func handleUIGestureRecognizerAction(_ recognizer: UIScreenEdgePanGestureRecognizer, context: Context) {
        guard isEnabled, recognizer.state == .ended else { return }
        let translation = recognizer.translation(in: recognizer.view)
        guard translation.x >= Size.hit, translation.x > abs(translation.y) else { return }
        openMenu()
    }

    final class Coordinator: NSObject, UIGestureRecognizerDelegate {
        func gestureRecognizer(_ gestureRecognizer: UIGestureRecognizer,
                               shouldRecognizeSimultaneouslyWith other: UIGestureRecognizer) -> Bool {
            other.view is UIScrollView
        }
    }
}
