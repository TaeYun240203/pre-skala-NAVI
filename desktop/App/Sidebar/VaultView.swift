import SkalaCore
import SwiftUI

enum VaultListState {
    case loading, empty, list([VaultItem]), failed(String), notConfigured
}

struct VaultView: View {
    let model: AppModel
    let preview: VaultListState?
    @Binding var items: [VaultItem]
    @State private var page: VaultListState = .loading
    @State private var reload = 0
    @State private var selected: VaultItem?
    @State private var deleting = false
    @State private var error: String?

    private var configured: Bool {
        if let preview {
            if case .notConfigured = preview { return false }
            return true
        }
        return model.config.vaultBase != nil
    }

    init(model: AppModel, items: Binding<[VaultItem]>, preview: VaultListState? = nil) {
        self.model = model
        self.preview = preview
        _items = items
        _page = State(initialValue: preview ?? .loading)
    }

    var body: some View {
        Form {
            if let error { Section { PageErrorRow(text: error) } }
            Section {
                listContent
            }
            .accessibilityIdentifier("vault.list")
            Section {
                Button {
                    model.profilePage = .vaultAdd
                } label: {
                    Label("추가", systemImage: Symbols.add)
                }
                .disabled(!configured)
                .accessibilityIdentifier("vault.add")
            } footer: {
                if !configured { Text("보관할 곳이 아직 연결되지 않았어요.") }
            }
        }
        .formStyle(.grouped)
        .task(id: reload) {
            guard preview == nil else { return }
            page = .loading
            await load(mutationError: nil)
        }
        .confirmationDialog("이 항목을 지울까요?", isPresented: deletionPresented,
                            titleVisibility: .visible, presenting: selected) { item in
            Button("지우기", role: .destructive) { Task { await delete(item) } }
                .accessibilityIdentifier("vault.delete.confirm")
            Button("취소", role: .cancel) {}
        } message: { item in
            Text("\(item.label)의 값이 볼트에서 지워져요. 되돌릴 수 없어요.")
        }
    }

    @ViewBuilder
    private var listContent: some View {
        switch page {
        case .notConfigured:
            Text("볼트가 연결되지 않았어요").foregroundStyle(.secondary)
        case .loading:
            LoadingRow()
        case .empty:
            Text("보관한 것이 없어요").foregroundStyle(.secondary)
        case .failed(let message):
            LoadFailedRow(text: message) { reload += 1 }
        case .list(let rows):
            ForEach(rows, id: \.id) { item in
                row(item)
                    .contextMenu { deleteButton(item) }
                    .swipeActions(edge: .trailing, allowsFullSwipe: false) { deleteButton(item) }
            }
        }
    }

    private func row(_ item: VaultItem) -> some View {
        let isCard = item.kind == "card"
        let isProfile = item.kind == "profile"
        let host = isProfile ? "프로필" : (URL(string: item.site)?.host ?? item.site)
        let kind = isCard ? "카드" : "로그인"
        let hint = isCard ? item.hint.map { ", 끝자리 \($0)" } ?? "" : ""
        return HStack(spacing: Space.s) {
            Label {
                VStack(alignment: .leading, spacing: Space.xs) {
                    Text(item.label)
                    Text(host).font(.footnote).foregroundStyle(.secondary)
                }
            } icon: {
                Image(systemName: isProfile ? "person" : (isCard ? Symbols.vaultCard : Symbols.vault))
                    .foregroundStyle(.secondary)
            }
            Spacer(minLength: Space.s)
            Text(VaultRules.masked(item)).foregroundStyle(.secondary)
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(isProfile ? "\(item.label), 프로필" : "\(item.label), \(host), \(kind)\(hint)")
        .accessibilityIdentifier("vault.row")
    }

    private func deleteButton(_ item: VaultItem) -> some View {
        Button(role: .destructive) {
            selected = item
        } label: {
            Label("지우기", systemImage: Symbols.trash)
        }
        .disabled(deleting)
        .accessibilityIdentifier("vault.delete")
    }

    private var deletionPresented: Binding<Bool> {
        Binding(get: { selected != nil }, set: { if !$0 { selected = nil } })
    }

    private func load(mutationError: String?) async {
        guard configured else {
            page = .notConfigured
            return
        }
        do {
            let received = try await model.vault.items()
            items = received
            let visible = received.filter { $0.kind == "profile" || VaultKind(rawValue: $0.kind) != nil }
            page = visible.isEmpty ? .empty : .list(visible)
            log("vault", "listed count=\(received.count)")
        } catch is CancellationError {
            return
        } catch {
            let failure = (error as? HTTPError) ?? .transport
            if case .status(503, _) = failure {
                page = .failed("지금은 확인할 수 없어요. 잠시 뒤에 다시 해 주세요")
            } else {
                page = .failed("목록을 불러오지 못했어요")
            }
            log("vault", "list failed \(failure.logDescription)")
        }
        error = mutationError
    }

    private func delete(_ item: VaultItem) async {
        guard preview == nil, !deleting else { return }
        deleting = true
        defer { deleting = false }
        do {
            try await model.vault.delete(item.id)
            log("vault", "deleted")
            await load(mutationError: nil)
        } catch HTTPError.status(404, _) {
            await load(mutationError: nil)
        } catch {
            let failure = (error as? HTTPError) ?? .transport
            log("vault", "delete failed \(failure.logDescription)")
            await load(mutationError: "지우지 못했어요. 다시 해 주세요")
        }
    }
}
