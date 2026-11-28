import SkalaCore
import SwiftUI

@MainActor
struct SchedulesView: View {
    let model: AppModel
    @State private var state: PageLoad<[Schedule]> = .loading
    @State private var failedChange: String?
    @State private var changing = false

    var body: some View {
        Group {
            if state.value?.isEmpty == true && failedChange == nil {
                empty
            } else {
                Form {
                    if let failedChange { Section { ChangeFailedRow(text: failedChange) } }
                    switch state {
                    case .loading:
                        Section { LoadingRow() }
                    case .failed:
                        Section { LoadFailedRow { Task { await load() } } }
                    case let .loaded(schedules) where schedules.isEmpty:
                        Section { empty }
                    case let .loaded(schedules):
                        Section {
                            ForEach(schedules, id: \.scheduleId) { schedule in
                                ScheduleRow(schedule: schedule, onToggle: { on in
                                    change(schedule, enabled: on)
                                }, onDelete: {
                                    change(schedule, enabled: nil)
                                })
                            }
                        } footer: {
                            Text("새 예약은 채팅에서 말하면 생겨요.")
                        }
                    }
                }
                .formStyle(.grouped)
            }
        }
        .navigationTitle("예약")
        .navigationBarTitleDisplayMode(.inline)
        .task { await load() }
    }

    private var empty: some View {
        ContentUnavailableView("예약이 없어요", systemImage: "calendar",
                              description: Text("채팅에서 “매일 9시에 뉴스 모아 줘”처럼 말하면 여기에 생겨요."))
    }

    private func load(showSpinner: Bool = true) async {
        if let shot = ShotState.current {
            switch shot {
            case .schedulesEmpty: state = .loaded([])
            case .schedulesLoading: state = .loading
            case .schedulesFailed: state = .failed
            default: state = .loaded(ShotFixture.schedules.schedules)
            }
            return
        }
        if showSpinner { state = .loading }
        do {
            let schedules = try await model.harnessAPI.schedules()
            guard !Task.isCancelled else { return }
            state = .loaded(schedules)
            failedChange = nil
        } catch {
            if !Task.isCancelled { state = .failed }
        }
    }

    private func change(_ schedule: Schedule, enabled: Bool?) {
        guard ShotState.current == nil, !changing else { return }
        changing = true
        Task {
            defer { changing = false }
            var message: String?
            do {
                if let enabled {
                    _ = try await model.harnessAPI.setEnabled(schedule.scheduleId, enabled: enabled)
                } else {
                    try await model.harnessAPI.delete(schedule.scheduleId)
                }
                failedChange = nil
            } catch HTTPError.status(404, _) {
                failedChange = nil
            } catch {
                message = enabled == nil ? "지우지 못했어요. 다시 해 주세요" : "바꾸지 못했어요. 다시 해 주세요"
            }
            await load(showSpinner: false)
            if let message { failedChange = message }
        }
    }
}

@MainActor
struct ScheduleRow: View {
    let schedule: Schedule
    let onToggle: @MainActor (Bool) -> Void
    let onDelete: () -> Void

    var body: some View {
        HStack(spacing: Space.m) {
            VStack(alignment: .leading, spacing: Space.xs) {
                Text(schedule.title)
                Text("다음 \(date) · \(repetition)")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
            }
            Spacer(minLength: Space.s)
            Toggle(schedule.title, isOn: Binding(get: { schedule.enabled }, set: { onToggle($0) }))
                .labelsHidden()
                .toggleStyle(.switch)
                .tint(Color("AccentColor"))
            Button(role: .destructive, action: onDelete) {
                Label("지우기", systemImage: "trash").labelStyle(.iconOnly)
            }
            .buttonStyle(.borderless)
            .accessibilityIdentifier("schedules.delete")
        }
    }

    private var date: String {
        guard let date = schedule.nextAt.flatMap(SkalaTime.parse) else { return "—" }
        return date.formatted(.dateTime.month().day().hour().minute())
    }

    private var repetition: String {
        switch schedule.repeat {
        case "once": return "한 번"
        case "daily": return "매일"
        case "weekdays": return "평일"
        case "weekly": return "매주"
        default: return schedule.repeat
        }
    }
}
