import SkalaCore
import SwiftUI

@MainActor
enum VaultListState {
    case notConfigured, loading, empty, list([VaultItem]), failed(String)

    var items: [VaultItem] {
        if case let .list(items) = self { return items }
        return []
    }

    var isConfigured: Bool {
        if case .notConfigured = self { return false }
        return true
    }
}

@MainActor
struct VaultView: View {
    let model: AppModel
    @State private var state: VaultListState
    @State private var failedChange = false
    @State private var pendingDelete: VaultItem?
    @State private var deleting: Set<String> = []
    @State private var adding = false

    init(model: AppModel) {
        self.model = model
        _state = State(initialValue: model.vaultAPI == nil ? .notConfigured : .loading)
    }

    var body: some View {
        Form {
            if failedChange {
                Section { ChangeFailedRow(text: "지우지 못했어요. 다시 해 주세요") }
            }
            Section {
                switch state {
                case .notConfigured:
                    Text("볼트가 연결되지 않았어요").foregroundStyle(.secondary)
                case .loading:
                    LoadingRow()
                case .empty:
                    Text("보관한 것이 없어요").foregroundStyle(.secondary)
                case let .failed(text):
                    LoadFailedRow(text: text) { Task { await load() } }
                case let .list(items):
                    ForEach(items, id: \.id) { item in row(item) }
                }
            }
            .accessibilityIdentifier("vault.list")

            Section {
                Button {
                    if ShotState.current == nil { adding = true }
                } label: {
                    Label("추가", systemImage: "plus")
                }
                .disabled(!state.isConfigured)
                .accessibilityIdentifier("vault.add")
            } footer: {
                if !state.isConfigured { Text("보관할 곳이 아직 연결되지 않았어요.") }
            }
        }
        .formStyle(.grouped)
        .navigationTitle("볼트")
        .navigationBarTitleDisplayMode(.inline)
        .task { await load() }
        .sheet(isPresented: $adding) {
            if let api = model.vaultAPI {
                VaultAddSheet(api: api, existing: state.items) {
                    Task { await load() }
                }
            }
        }
    }

    private func row(_ item: VaultItem) -> some View {
        VaultRow(item: item)
            .swipeActions(edge: .trailing, allowsFullSwipe: false) { deleteButton(item) }
            .contextMenu { deleteButton(item) }
            .confirmationDialog("이 항목을 지울까요?", isPresented: Binding(
                get: { pendingDelete?.id == item.id },
                set: { if !$0 && pendingDelete?.id == item.id { pendingDelete = nil } }
            ), titleVisibility: .visible) {
                Button("지우기", role: .destructive) { delete(item) }
                    .accessibilityIdentifier("vault.delete.confirm")
                Button("취소", role: .cancel) {}
            } message: {
                Text("\(item.label)의 값이 볼트에서 지워져요. 되돌릴 수 없어요.")
            }
    }

    private func deleteButton(_ item: VaultItem) -> some View {
        Button(role: .destructive) {
            if ShotState.current == nil { pendingDelete = item }
        } label: {
            Label("지우기", systemImage: "trash")
        }
        .disabled(deleting.contains(item.id))
        .accessibilityIdentifier("vault.delete")
    }

    private func load() async {
        if let shot = ShotState.current {
            switch shot {
            case .vaultNotconfigured: state = .notConfigured
            case .vaultLoading: state = .loading
            case .vaultEmpty: state = .empty
            case .vaultFailed: state = .failed("목록을 불러오지 못했어요")
            default: state = .list(ShotFixture.vaultItems.items)
            }
            await Task.yield()
            if shot == .vaultDeleteConfirm { pendingDelete = state.items.dropFirst().first }
            if shot.showsVaultForm { adding = true }
            return
        }
        guard let api = model.vaultAPI else { return }
        state = .loading
        do {
            let items = try await api.items()
            guard !Task.isCancelled else { return }
            state = items.isEmpty ? .empty : .list(items)
            failedChange = false
        } catch HTTPError.status(503, _) {
            state = .failed("지금은 확인할 수 없어요. 잠시 뒤에 다시 해 주세요")
        } catch {
            if !Task.isCancelled { state = .failed("목록을 불러오지 못했어요") }
        }
    }

    private func delete(_ item: VaultItem) {
        guard ShotState.current == nil, let api = model.vaultAPI,
              deleting.insert(item.id).inserted else { return }
        Task {
            defer { deleting.remove(item.id) }
            do {
                try await api.delete(item.id)
                failedChange = false
                await load()
            } catch HTTPError.status(404, _) {
                await load()
            } catch {
                failedChange = true
            }
        }
    }
}

@MainActor
struct VaultRow: View {
    let item: VaultItem

    private var host: String { item.kind == "profile" ? "프로필" : VaultRules.host(of: item.site) }
    private var isCard: Bool { item.kind == "card" }

    var body: some View {
        HStack(spacing: Space.s) {
            Label {
                VStack(alignment: .leading, spacing: Space.xs) {
                    Text(item.label)
                    Text(host).font(.footnote).foregroundStyle(.secondary)
                }
            } icon: {
                Image(systemName: item.kind == "profile" ? "person" : (isCard ? "creditcard" : "key")).foregroundStyle(.secondary)
            }
            Spacer(minLength: Space.s)
            Text(VaultRules.masked(item)).foregroundStyle(.secondary)
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(accessibleName)
        .accessibilityIdentifier("vault.row")
    }

    private var accessibleName: String {
        if item.kind == "profile" { return "\(item.label), 프로필" }
        let name = "\(item.label), \(host), \(isCard ? "카드" : "로그인")"
        if isCard, let hint = item.hint { return name + ", 끝자리 \(hint)" }
        return name
    }
}
