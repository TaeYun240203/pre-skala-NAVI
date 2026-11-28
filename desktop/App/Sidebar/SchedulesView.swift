import SkalaCore
import SwiftUI

struct SchedulesView: View {
    let model: AppModel
    let preview: PageLoad<[Schedule]>?
    @State private var page: PageLoad<[Schedule]> = .loading
    @State private var reload = 0
    @State private var pendingDelete: Schedule?
    @State private var changing = false
    @State private var error: String?

    init(model: AppModel, preview: PageLoad<[Schedule]>? = nil) {
        self.model = model
        self.preview = preview
        _page = State(initialValue: preview ?? .loading)
    }

    var body: some View {
        Group {
            if case .loaded(let rows) = page, rows.isEmpty, error == nil {
                empty
            } else {
                Form {
                    if let error { Section { PageErrorRow(text: error) } }
                    switch page {
                    case .loading: Section { LoadingRow() }
                    case .failed(let text): Section { LoadFailedRow(text: text) { reload += 1 } }
                    case .loaded(let rows):
                        if rows.isEmpty {
                            Section { empty }
                        } else {
                            Section {
                                ForEach(rows, id: \.scheduleId) { row in
                                    ScheduleRow(schedule: row, changing: changing) { enabled in
                                        Task { await setEnabled(row, enabled) }
                                    } delete: {
                                        pendingDelete = row
                                    }
                                }
                            } footer: {
                                Text("새 예약은 채팅에서 말하면 생겨요.")
                            }
                        }
                    }
                }
                .formStyle(.grouped)
            }
        }
        .task(id: reload) { await load() }
        .alert("이 예약을 지울까요?", isPresented: deletePresented, presenting: pendingDelete) { row in
            Button("지우기", role: .destructive) { Task { await delete(row) } }
            Button("취소", role: .cancel) {}
        } message: { row in
            Text("‘\(row.title)’ 예약이 목록에서 사라져요.")
        }
    }

    private var empty: some View {
        ContentUnavailableView("예약이 없어요", systemImage: Symbols.schedules,
                               description: Text("채팅에서 “매일 9시에 뉴스 모아 줘”처럼 말하면 여기에 생겨요."))
    }

    private var deletePresented: Binding<Bool> {
        Binding(get: { pendingDelete != nil }, set: { if !$0 { pendingDelete = nil } })
    }

    private func load() async {
        guard preview == nil else { return }
        page = .loading
        await refresh(mutationError: nil)
    }

    private func refresh(mutationError: String?) async {
        do {
            page = .loaded(try await model.harness.schedules())
        } catch is CancellationError {
            return
        } catch {
            if case .loaded = page {} else { page = .failed("불러오지 못했어요") }
        }
        error = mutationError
    }

    private func setEnabled(_ row: Schedule, _ enabled: Bool) async {
        guard preview == nil else { return }
        guard !changing else { return }
        changing = true
        defer { changing = false }
        do {
            let saved = try await model.harness.setEnabled(row.scheduleId, enabled: enabled)
            if case .loaded(var rows) = page, let index = rows.firstIndex(where: { $0.scheduleId == row.scheduleId }) {
                rows[index] = saved
                page = .loaded(rows)
            }
            error = nil
        } catch HTTPError.status(404, _) {
            await refresh(mutationError: nil)
        } catch {
            await refresh(mutationError: "바꾸지 못했어요. 다시 해 주세요")
        }
    }

    private func delete(_ row: Schedule) async {
        guard preview == nil else { return }
        guard !changing else { return }
        changing = true
        defer { changing = false }
        do {
            try await model.harness.delete(row.scheduleId)
            await refresh(mutationError: nil)
        } catch HTTPError.status(404, _) {
            await refresh(mutationError: nil)
        } catch {
            await refresh(mutationError: "지우지 못했어요. 다시 해 주세요")
        }
    }
}

private struct ScheduleRow: View {
    let schedule: Schedule
    let changing: Bool
    let setEnabled: (Bool) -> Void
    let delete: () -> Void

    private var next: String {
        guard let at = schedule.nextAt, let date = SkalaTime.parse(at) else { return "—" }
        return date.formatted(.dateTime.month().day().hour().minute())
    }

    private var frequency: String {
        switch schedule.repeat {
        case "once": "한 번"
        case "daily": "매일"
        case "weekdays": "평일"
        case "weekly": "매주"
        default: schedule.repeat
        }
    }

    var body: some View {
        HStack(spacing: Space.m) {
            VStack(alignment: .leading, spacing: Space.xs) {
                Text(schedule.title)
                Text("다음 \(next) · \(frequency)").font(.footnote).foregroundStyle(.secondary)
            }
            Spacer(minLength: Space.s)
            Toggle(schedule.title, isOn: Binding(get: { schedule.enabled }, set: setEnabled))
                .labelsHidden()
                .toggleStyle(.switch)
                .tint(Palette.accent)
                .disabled(changing)
            Button(role: .destructive, action: delete) { Label("지우기", systemImage: Symbols.trash) }
                .labelStyle(.iconOnly)
                .buttonStyle(.borderless)
                .disabled(changing)
                .accessibilityIdentifier("schedules.delete")
        }
    }
}
