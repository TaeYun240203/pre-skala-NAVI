import DeskCore
import SwiftUI

struct MainView: View {
    let model: AppModel
    @Environment(\.renderMode) private var renderMode

    var body: some View {
        @Bindable var model = model
        Group {
            if renderMode {
                HStack(spacing: 0) {
                    SidebarView(model: model).frame(width: Size.macSidebarWidth)
                    Divider()
                    ChatView(store: model.chat, executor: model.executor)
                    if model.panel.isOpen {
                        Divider()
                        RightPanelView(model: model).frame(width: Size.macPanelWidth)
                    }
                }
                .navigationTitle("채팅")
                .toolbar { panelToolbar }
            } else {
                NavigationSplitView(columnVisibility: .constant(.all)) {
                    SidebarView(model: model)
                        .navigationSplitViewColumnWidth(Size.macSidebarWidth)
                        .toolbar(removing: .sidebarToggle)
                } detail: {
                    ChatView(store: model.chat, executor: model.executor)
                        .frame(minWidth: 320)
                        .navigationTitle("채팅")
                        .toolbar { panelToolbar }
                        .inspector(isPresented: Binding(get: { model.panel.isOpen }, set: model.setPanelOpen)) {
                            RightPanelView(model: model)
                                .inspectorColumnWidth(min: 300, ideal: Size.macPanelWidth, max: 900)
                        }
                }
            }
        }
        .sheet(item: $model.sheet) { item in
            SheetContent(item: item, model: model)
        }
    }

    @ToolbarContentBuilder
    private var panelToolbar: some ToolbarContent {
        ToolbarItem(placement: .primaryAction) {
            Toggle(isOn: tabBinding(.terminal)) { Label("터미널", systemImage: Symbols.terminal) }
                .toggleStyle(.button)
                .accessibilityIdentifier("chat.terminal")
        }
        .sharedBackgroundVisibility(renderMode ? .hidden : .automatic)
        ToolbarSpacer(.fixed, placement: .primaryAction)
        ToolbarItem(placement: .primaryAction) {
            Toggle(isOn: tabBinding(.screen)) { Label("워크스페이스 화면", systemImage: Symbols.display) }
                .toggleStyle(.button)
                .accessibilityIdentifier("chat.monitor")
        }
        .sharedBackgroundVisibility(renderMode ? .hidden : .automatic)
    }

    private func tabBinding(_ tab: PanelTab) -> Binding<Bool> {
        Binding(get: { model.panel.isOpen && model.panel.tab == tab }, set: { _ in model.pressPanel(tab) })
    }
}

struct SheetContent: View {
    let item: SidebarItem
    let model: AppModel

    var body: some View {
        if item == .profile {
            ProfileSheet(model: model)
        } else {
            MacSheetView(title: item.title) {
                switch item {
                case .settings: SettingsView(preview: model.isPreview)
                case .integrations: IntegrationsView(model: model, preview: model.previewData?.integrations)
                case .schedules: SchedulesView(model: model, preview: model.previewData?.schedules)
                case .account: AccountView(model: model, preview: model.previewData?.account)
                case .profile: EmptyView()
                }
            }
        }
    }
}

enum MacSheetFooter {
    case close
    case form(onCancel: () -> Void, onSave: () -> Void, canSave: Bool, isSaving: Bool)
}

struct MacSheetView<Content: View>: View {
    let title: String
    let back: (title: String, action: () -> Void)?
    let footer: MacSheetFooter
    let content: Content
    @Environment(\.dismiss) private var dismiss

    init(title: String, back: (title: String, action: () -> Void)? = nil, footer: MacSheetFooter = .close,
         @ViewBuilder content: () -> Content) {
        self.title = title
        self.back = back
        self.footer = footer
        self.content = content()
    }

    var body: some View {
        VStack(spacing: 0) {
            ZStack {
                Text(title).font(.headline)
                if let back {
                    HStack {
                        Button(action: back.action) { Label(back.title, systemImage: Symbols.back) }
                            .buttonStyle(.borderless)
                            .accessibilityIdentifier("sheet.back")
                        Spacer()
                    }
                }
            }
            .padding(.horizontal, Space.l)
            .padding(.top, Space.l)
            content.frame(maxHeight: .infinity)
            Divider()
            HStack(spacing: Space.s) {
                Spacer()
                switch footer {
                case .close:
                    Button("닫기") { dismiss() }
                        .keyboardShortcut(.cancelAction)
                        .accessibilityIdentifier("sheet.close")
                case let .form(onCancel, onSave, canSave, isSaving):
                    Button("취소", action: onCancel)
                        .keyboardShortcut(.cancelAction)
                        .accessibilityIdentifier("vault.form.cancel")
                    if isSaving {
                        ProgressView().controlSize(.small)
                    } else {
                        Button("저장", action: onSave)
                            .buttonStyle(.borderedProminent)
                            .keyboardShortcut(.defaultAction)
                            .disabled(!canSave)
                            .accessibilityIdentifier("vault.form.save")
                    }
                }
            }
            .padding(Space.l)
        }
        .frame(width: Size.macSheet.width, height: Size.macSheet.height)
    }
}
